const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const {test} = require('node:test');
const {chromium} = require('playwright');

const staticDir = path.resolve(__dirname, '../../app/static');
const firstRepo = {id: 1, owner: 'example', repo: 'docs', full_name: 'example/docs',
  description: 'Project documentation', language: 'Markdown', visibility: 'public', default_branch: 'main'};
const secondRepo = {id: 2, owner: 'example', repo: 'private-app', full_name: 'example/private-app',
  description: 'Private workspace', language: 'Python', visibility: 'private', default_branch: 'trunk'};
const issue = {number: 7, title: 'Layout regression', author: 'reporter', state: 'open',
  labels: ['bug'], created_at: '2025-01-01T00:00:00Z'};
const result = {issue_title: issue.title, issue_number: issue.number, classification: 'bug',
  priority: 'low', summary: 'An overlapping control was reported.', suggested_labels: ['bug'],
  maintainer_response: 'Thank you for the report.', potential_duplicates: [], manual_review_required: false};

function fixture() {
  let selected = null;
  let github = {login: 'octo'};
  const tasks = [];
  const events = [];
  const requests = [];
  let firstRepoRequest = true;

  function record(event, task = null) {
    events.unshift({event, repository: selected.full_name, status: task?.status, issue_number: task?.issue_number,
      created_at: Date.now()});
  }

  function createTask(kind, status, output) {
    const task = {id: String(tasks.length + 1).padStart(32, '0'), kind, status, result: output,
      repository: selected.full_name, issue_number: issue.number, created_at: Date.now(), updated_at: Date.now()};
    tasks.unshift(task);
    record(kind === 'fix' ? 'fix_requested' : 'triage_requested', task);
    if (status === 'completed') record('task_result', task);
    return task;
  }

  const server = http.createServer(async (request, response) => {
    const url = new URL(request.url, 'http://fixture.test');
    const endpoint = url.pathname;
    requests.push([request.method, request.url]);
    function json(data, status = 200) {
      response.writeHead(status, {'Content-Type': 'application/json'});
      response.end(JSON.stringify(data));
    }

    if (endpoint.startsWith('/workspace')) {
      response.writeHead(200, {'Content-Type': 'text/html'});
      response.end(fs.readFileSync(path.join(staticDir, 'index.html'), 'utf8'));
      return;
    }
    const assets = {'/assets/workspace.js': ['workspace.js', 'text/javascript'],
      '/assets/theme.css': ['theme.css', 'text/css'],
      '/assets/inter-v4.1.woff2': ['inter-v4.1.woff2', 'font/woff2']};
    if (endpoint in assets) {
      const [name, contentType] = assets[endpoint];
      response.writeHead(200, {'Content-Type': contentType});
      response.end(fs.readFileSync(path.join(staticDir, name)));
      return;
    }
    if (endpoint === '/api/workspace') return json({repository: selected, github, github_configured: true});
    if (endpoint === '/api/repositories') {
      if (firstRepoRequest) {
        firstRepoRequest = false;
        return json({detail: 'GitHub is temporarily unavailable.'}, 502);
      }
      const secondPage = url.searchParams.get('page') === '2';
      return json({items: [secondPage ? secondRepo : firstRepo], has_more: !secondPage});
    }
    if (endpoint === '/api/workspace/repository' && request.method === 'PUT') {
      if (request.headers['x-issuepilot-request'] !== 'workspace') return json({detail: 'Blocked'}, 403);
      const body = JSON.parse(await new Promise(resolve => {
        let raw = '';
        request.on('data', chunk => { raw += chunk; });
        request.on('end', () => resolve(raw));
      }));
      selected = [firstRepo, secondRepo].find(repo => repo.owner === body.owner && repo.repo === body.repo);
      record('repository_selected');
      return json(selected);
    }
    if (endpoint === '/api/workspace/github' && request.method === 'DELETE') {
      github = null;
      selected = null;
      return json({disconnected: true});
    }
    if (endpoint === '/issues/example/private-app') {
      const found = url.searchParams.get('state') !== 'closed' && ['#7', ''].includes(url.searchParams.get('q'));
      return json({items: found ? [issue] : [], has_more: false});
    }
    if (endpoint.endsWith('/7/triage') || endpoint.endsWith('/triage-latest')) {
      createTask('triage', 'completed', result);
      return json(result);
    }
    if (endpoint.endsWith('/7/fix')) {
      const task = createTask('fix', 'pending', null);
      task.provider_job = 'fixture-copilot-job';
      return json({task_id: task.id, status: task.status});
    }
    if (endpoint.endsWith('/refresh')) {
      const task = tasks.find(item => endpoint.includes(item.id));
      task.status = 'running';
      return json(task);
    }
    if (endpoint === '/api/tasks') return json({items: tasks, has_more: false});
    if (endpoint === '/api/activity') return json({items: events, has_more: false});
    return json({detail: 'Fixture endpoint missing'}, 404);
  });
  return {server, requests};
}

test('workspace navigation, filters, selection, tasks, activity and mobile controls', {timeout: 30_000}, async () => {
  const {server, requests} = fixture();
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const browser = await chromium.launch();
  try {
    const origin = 'http://127.0.0.1:' + server.address().port;
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const nav = page.getByRole('navigation', {name: 'Workspace'});
    const changeView = name => nav.getByRole('button', {name, exact: false}).click();
    await page.goto(origin + '/workspace');
    await changeView('Issues');
    await page.getByText('Choose a repository to view and triage its issues.').waitFor();
    await page.getByRole('button', {name: 'Choose repository', exact: true}).click();
    await page.getByText('GitHub is temporarily unavailable.').waitFor();
    await page.getByRole('button', {name: 'Retry', exact: true}).click();
    await page.getByText('example/private-app', {exact: true}).waitFor();
    assert(requests.some(([, url]) => url === '/api/repositories?page=2'));
    await page.getByRole('searchbox', {name: 'Search repositories'}).fill('private-app');
    assert.equal(await page.getByText('example/docs', {exact: true}).count(), 0);
    await page.getByRole('button', {name: 'Select repository'}).click();
    await page.getByRole('heading', {name: '#7 Layout regression'}).waitFor();
    assert.equal(await page.locator('#branchName').textContent(), 'trunk');
    const context = page.getByRole('complementary', {name: 'Repository and agent context'});
    assert(await context.isVisible());
    const repositoryPicker = page.locator('#repositoryPicker');
    await repositoryPicker.click();
    const dropdown = page.getByRole('group', {name: 'Repositories', exact: true});
    await dropdown.getByRole('button', {name: 'example/docs'}).waitFor();
    assert.equal(await dropdown.getByRole('button', {name: 'example/private-app'}).getAttribute('aria-current'), 'true');
    await page.keyboard.press('Escape');
    assert.equal(await repositoryPicker.getAttribute('aria-expanded'), 'false');
    assert(await repositoryPicker.evaluate(button => document.activeElement === button));
    await page.getByRole('combobox', {name: 'Issue state'}).selectOption('closed');
    await page.getByText('No issues match these filters.').waitFor();
    await page.getByRole('combobox', {name: 'Issue state'}).selectOption('open');
    await page.getByRole('searchbox', {name: 'Search issues'}).fill('#7');
    await page.getByRole('button', {name: 'Search', exact: true}).click();
    await page.getByText('@reporter').waitFor();
    await page.getByRole('button', {name: 'Triage', exact: true}).click();
    await page.getByText(result.summary).waitFor();
    await page.getByRole('status').filter({hasText: 'Reviewed issue #7'}).waitFor();
    await page.getByRole('button', {name: 'Request fix'}).click();
    assert.equal(requests.filter(([method, url]) => method === 'POST' && url.endsWith('/fix')).length, 0);
    await page.getByRole('textbox', {name: 'Describe the requested fix'}).fill('Fix the overlapping sidebar controls.');
    await page.getByRole('button', {name: 'Send to Copilot'}).click();
    await page.getByRole('heading', {name: 'Tasks', exact: true}).waitFor();
    await page.getByText('Pending', {exact: true}).waitFor();
    await page.getByText('Completed', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Check status'}).click();
    await page.getByText('Running', {exact: true}).waitFor();
    await changeView('Activity');
    await page.getByRole('heading', {name: 'Repository selected'}).waitFor();
    await page.getByRole('heading', {name: 'Task completed'}).waitFor();
    await changeView('Agents');
    await page.getByRole('heading', {name: 'GitHub Copilot'}).waitFor();
    await changeView('Home');
    await page.getByRole('textbox', {name: 'Message IssuePilot'}).fill('https://github.com/example/private-app');
    await page.getByRole('button', {name: 'Send message'}).click();
    await page.getByText(result.summary).waitFor();
    assert.equal(requests.filter(([method, url]) => method === 'POST' && url.endsWith('/triage-latest')).length, 1);
    assert(!requests.some(([, url]) => url.endsWith('/latest-open')));
    await changeView('Settings');
    await page.getByText('Connected as octo', {exact: true}).last().waitFor();
    await page.reload();
    await page.waitForFunction(() => document.getElementById('repoPillText').textContent === 'example/private-app');
    await page.setViewportSize({width: 390, height: 844});
    assert(await nav.isVisible());
    assert(await nav.getByRole('button', {name: 'Activity', exact: false}).isVisible());
    const contextToggle = page.getByRole('button', {name: 'Context', exact: true});
    await contextToggle.click();
    await context.getByRole('button', {name: 'Close context'}).waitFor();
    await page.keyboard.press('Escape');
    assert.equal(await contextToggle.getAttribute('aria-expanded'), 'false');
    await page.getByRole('button', {name: 'Disconnect', exact: true}).click();
    const connect = page.getByRole('link', {name: 'Connect GitHub', exact: true});
    await connect.waitFor();
    assert.equal(await connect.getAttribute('href'), '/auth/github?mode=connect');
    assert.equal(await page.locator('#repoPillText').textContent(), 'Choose a repository');
    await page.goto(origin + '/workspace?github=token-missing');
    await page.getByText('You are signed in, but Supabase did not return a GitHub access token.', {exact: false}).waitFor();
    assert.equal(await page.getByRole('link', {name: 'Reconnect GitHub'}).getAttribute('href'), '/auth/github?mode=connect');
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
    server.close();
  }
});

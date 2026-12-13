'use strict';

const views = {
  home: ['Home', ''],
  issues: ['Issues', '/issues'],
  repos: ['Repositories', '/repositories'],
  tasks: ['Tasks', '/tasks'],
  activity: ['Activity', '/activity'],
  agents: ['Agents', '/agents'],
  settings: ['Settings', '/settings'],
};
const moduleSection = document.getElementById('workspaceModule');
const moduleTitle = document.getElementById('moduleTitle');
const moduleBody = document.getElementById('moduleBody');
const moduleActions = document.getElementById('moduleActions');
const homeWorkspace = document.getElementById('homeWorkspace');
const contextRail = document.getElementById('contextRail');
const contextToggle = document.getElementById('contextToggle');
const repositoryPicker = document.getElementById('repositoryPicker');
const repositoryDropdown = document.getElementById('repositoryDropdown');
const repositoryOptions = document.getElementById('repositoryOptions');
const snackbar = document.getElementById('workspaceSnackbar');
const snackbarMessage = document.getElementById('snackbarMessage');
const snackbarDismiss = document.getElementById('snackbarDismiss');
let githubConnection = null;
let workspaceStateLoaded = false;
let githubConfigured = true;
let activeView = 'home';
let viewController;
let stateRequest = 0;
let workspaceStatePromise;
let firstRepositoryPage;
let recentRequest = 0;
let dropdownRequest;
let snackbarTimer;
let repositorySaving = false;
const selectionChannel = typeof BroadcastChannel === 'function'
  ? new BroadcastChannel('issuepilot.workspace.' + accountNamespace) : null;
const githubConnectPath = '/auth/github?mode=connect';
const githubMessages = {
  failed: 'GitHub authorization could not be completed. Try connecting again.',
  unavailable: 'GitHub authorization requires Supabase to be configured for this deployment.',
  'wrong-origin': 'Open the workspace on the address registered for its Supabase callback.',
  'account-mismatch': 'Supabase returned a different account. Use the GitHub identity linked to this account, or sign out and choose Continue with GitHub.',
  'token-missing': 'You are signed in, but Supabase did not return a GitHub access token. Reconnect GitHub to browse repositories.',
  'token-invalid': 'GitHub access could not be verified. Reconnect GitHub and grant repository access.',
  'limited-scope': 'GitHub did not grant private repository access. Reconnect GitHub to grant repository access.',
  'storage-unavailable': 'GitHub access could not be saved. The deployment needs working workspace storage and a GitHub token encryption key.',
};

function node(tag, className, content) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (content !== undefined) el.textContent = content;
  return el;
}

function control(label, handler, className = 'module-control') {
  const button = node('button', className, label);
  button.type = 'button';
  button.addEventListener('click', handler);
  return button;
}

function dismissSnackbar() {
  clearTimeout(snackbarTimer);
  snackbar.classList.remove('visible');
  snackbarDismiss.disabled = true;
  snackbarMessage.textContent = '';
}

function showSnackbar(message, {error = false} = {}) {
  clearTimeout(snackbarTimer);
  snackbar.dataset.error = error;
  snackbarMessage.textContent = message;
  snackbarDismiss.disabled = false;
  snackbar.classList.add('visible');
  scheduleSnackbarDismissal();
}

function scheduleSnackbarDismissal() {
  clearTimeout(snackbarTimer);
  if (snackbar.classList.contains('visible') && snackbar.dataset.error !== 'true' && !snackbar.matches(':hover, :focus-within')) {
    snackbarTimer = setTimeout(dismissSnackbar, 5000);
  }
}

function setContextOpen(open, restoreFocus = false) {
  contextRail.classList.toggle('is-open', open);
  contextToggle.setAttribute('aria-expanded', String(open));
  if (open) document.getElementById('contextClose').focus();
  else if (restoreFocus) contextToggle.focus();
}

function closeRepositoryDropdown({restoreFocus = false} = {}) {
  dropdownRequest?.abort();
  dropdownRequest = null;
  repositoryDropdown.hidden = true;
  repositoryPicker.setAttribute('aria-expanded', 'false');
  if (restoreFocus) repositoryPicker.focus();
}

async function openRepositoryDropdown() {
  setContextOpen(false);
  repositoryPicker.setAttribute('aria-expanded', 'true');
  repositoryDropdown.hidden = false;
  const controller = new AbortController();
  dropdownRequest = controller;
  const {signal} = controller;
  const status = node('div', 'dropdown-status', 'Loading repositories…');
  status.setAttribute('role', 'status');
  repositoryOptions.replaceChildren(status);
  try {
    if (!workspaceStateLoaded) await loadWorkspaceState();
    if (signal.aborted) return;
    if (!githubConnection) {
      status.textContent = 'Connect GitHub to choose a repository.';
      return;
    }
    const {items} = await loadRepositoryPage(1, signal);
    if (signal.aborted) return;
    const options = items.filter(repo => !sameRepository(repo, selectedRepository));
    if (selectedRepository) options.unshift(selectedRepository);
    if (!options.length) {
      status.textContent = 'No repositories are accessible.';
      return;
    }
    repositoryOptions.replaceChildren();
    for (const repo of options) {
      const option = control(repo.full_name, async () => {
        if (repositorySaving) return;
        if (sameRepository(repo, selectedRepository)) {
          closeRepositoryDropdown({restoreFocus: true});
          return;
        }
        option.disabled = true;
        try {
          await saveRepository(repo);
          if (!signal.aborted) closeRepositoryDropdown({restoreFocus: true});
          if (activeView === 'issues' || activeView === 'repos') renderWorkspaceView();
        } catch (error) {
          showSnackbar(error.message, {error: true});
        } finally {
          option.disabled = false;
        }
      }, 'module-control dropdown-option');
      if (sameRepository(repo, selectedRepository)) option.setAttribute('aria-current', 'true');
      repositoryOptions.append(option);
    }
  } catch (error) {
    if (!signal.aborted) status.textContent = error.message;
  }
}

function link(label, href, external = false) {
  const anchor = node('a', 'module-control', label);
  anchor.href = href;
  if (external) {
    anchor.target = '_blank';
    anchor.rel = 'noopener noreferrer';
  }
  return anchor;
}

function notice(container, message, retry, error = false) {
  const box = node('div', error ? 'module-notice module-error' : 'module-notice');
  const text = node('p', null, message);
  text.setAttribute('role', error ? 'alert' : 'status');
  box.append(text);
  if (retry) box.append(control('Retry', retry));
  container.replaceChildren(box);
}

function githubFailure(container, error, retry) {
  notice(container, error.message, retry, true);
  if (error.status === 409 && githubConfigured) container.firstChild.append(link('Reconnect GitHub', githubConnectPath));
}

async function workspaceFetch(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    credentials: 'same-origin',
    cache: 'no-store',
    headers: {...options.headers, 'X-IssuePilot-Request': 'workspace', 'X-IssuePilot-Account': accountNamespace},
  });
  if (response.status === 401) {
    window.location.assign('/signin');
    throw new Error('Your session expired. Please sign in again.');
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(typeof result.detail === 'string' ? result.detail : 'The request could not be completed. Try again.');
    error.status = response.status;
    throw error;
  }
  return result;
}

function writeOptions(method, data) {
  return {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)};
}

function issuePath(repo) {
  return '/issues/' + encodeURIComponent(repo.owner) + '/' + encodeURIComponent(repo.repo);
}

function dateText(timestamp) {
  return timestamp ? new Date(timestamp).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'}) : 'Unknown date';
}

function statusPill(status) {
  const label = status.charAt(0).toUpperCase() + status.slice(1);
  return node('span', 'pill module-status-' + status, label);
}

function row(title, description, metadata = []) {
  const card = node('article', 'module-row');
  const text = node('div');
  text.append(node('h2', null, title));
  if (description) text.append(node('p', null, description));
  if (metadata.length) {
    const details = node('div', 'module-meta');
    for (const item of metadata) details.append(typeof item === 'string' ? node('span', null, item) : item);
    text.append(details);
  }
  const actions = node('div', 'module-row-actions');
  card.append(text, actions);
  return {card, actions};
}

function loadWorkspaceState({fresh = false} = {}) {
  if (workspaceStatePromise && !fresh) return workspaceStatePromise;
  const request = ++stateRequest;
  const pending = workspaceFetch('/api/workspace').then(state => {
    if (stateRequest !== request) return;
    if (githubConnection?.login !== state.github?.login) firstRepositoryPage = null;
    githubConnection = state.github;
    githubConfigured = state.github_configured;
    workspaceStateLoaded = true;
    setRepository(state.repository);
    document.getElementById('githubSidebarStatus').textContent = githubConnection
      ? 'Connected as ' + githubConnection.login : 'GitHub is not connected';
    document.getElementById('githubSidebarButton').textContent = githubConnection ? 'Manage GitHub' : 'Connect GitHub';
  }).finally(() => {
    if (workspaceStatePromise === pending) workspaceStatePromise = null;
  });
  workspaceStatePromise = pending;
  return pending;
}

async function loadRepositoryPage(page, signal) {
  if (page === 1 && firstRepositoryPage?.expires > Date.now()) return firstRepositoryPage.data;
  const login = githubConnection?.login;
  const data = await workspaceFetch('/api/repositories?page=' + page, {signal});
  if (page === 1 && login === githubConnection?.login && !signal.aborted) {
    firstRepositoryPage = {data, expires: Date.now() + 30_000};
  }
  return data;
}

async function saveRepository(repo) {
  if (repositorySaving) throw new Error('A repository selection is already in progress.');
  repositorySaving = true;
  try {
    const selected = await workspaceFetch('/api/workspace/repository', writeOptions('PUT', {owner: repo.owner, repo: repo.repo}));
    ++stateRequest;
    setRepository(selected);
    selectionChannel?.postMessage('selection');
    showSnackbar('Selected ' + selected.full_name);
    return selected;
  } finally {
    repositorySaving = false;
  }
}

function fromLocation() {
  return Object.keys(views).find(key => '/workspace' + views[key][1] === location.pathname) || 'home';
}

function navigateWorkspace(view, {replace = false, focus = true} = {}) {
  if (!(view in views)) return;
  closeRepositoryDropdown();
  setContextOpen(false);
  const path = '/workspace' + views[view][1];
  if (location.pathname !== path) history[replace ? 'replaceState' : 'pushState']({}, '', path);
  activeView = view;
  for (const button of document.querySelectorAll('[data-nav]')) {
    const current = button.dataset.nav === view;
    button.classList.toggle('current', current);
    if (current) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  homeWorkspace.hidden = view !== 'home';
  moduleSection.hidden = view === 'home';
  conversationSearch.hidden = view !== 'home';
  if (view !== 'home') {
    moduleTitle.textContent = views[view][0];
    moduleSection.scrollTop = 0;
    if (focus) moduleTitle.focus();
  }
  renderWorkspaceView();
}

async function renderWorkspaceView() {
  viewController?.abort();
  const controller = new AbortController();
  viewController = controller;
  const {signal} = controller;
  const view = activeView;
  if (view === 'home') {
    refreshRecentTasks();
    return;
  }
  moduleActions.replaceChildren();
  notice(moduleBody, 'Loading ' + views[view][0].toLowerCase() + '…');
  try {
    if (!workspaceStateLoaded && ['repos', 'issues', 'settings', 'agents'].includes(view)) await loadWorkspaceState();
    if (signal.aborted) return;
    if (view === 'repos') await renderRepositories(signal);
    if (view === 'issues') renderIssues(signal);
    if (view === 'tasks' || view === 'activity') await renderHistory(view, signal);
    if (view === 'agents' || view === 'settings') renderConnection(view);
  } catch (error) {
    if (!signal.aborted) notice(moduleBody, error.message, renderWorkspaceView, true);
  }
}

function connectNotice(container) {
  notice(container, githubConfigured ? 'Connect GitHub to browse repositories your account can access.'
    : 'GitHub repository access is unavailable. Check the Supabase and token storage settings.');
  if (githubConfigured) container.firstChild.append(link('Connect GitHub', githubConnectPath));
}

function renderConnection(view) {
  const section = node('div', 'module-list');
  if (view === 'agents') {
    const triage = row('Issue triage', 'Analyze issues, suggest labels and replies, and find possible duplicates.');
    triage.actions.append(control('Open issues', () => navigateWorkspace('issues')));
    const copilot = row('GitHub Copilot', 'Request a pull request from an open issue in a repository where you have write access.');
    copilot.actions.append(control('View tasks', () => navigateWorkspace('tasks')));
    section.append(triage.card, copilot.card);
  }
  const connection = row('GitHub connection', githubConnection ? 'Connected as ' + githubConnection.login
    : githubConfigured ? 'Connect GitHub to access your repositories.' : 'GitHub repository access is unavailable. Check the Supabase and token storage settings.');
  if (githubConfigured) connection.actions.append(link(githubConnection ? 'Reconnect GitHub' : 'Connect GitHub', githubConnectPath));
  if (githubConnection) {
    const disconnect = control('Disconnect', async () => {
      disconnect.disabled = true;
      try {
        await workspaceFetch('/api/workspace/github', {method: 'DELETE'});
        await loadWorkspaceState({fresh: true});
        selectionChannel?.postMessage('selection');
        renderWorkspaceView();
      } catch (error) {
        label.textContent = error.message;
        disconnect.disabled = false;
      }
    });
    const label = node('span', 'module-error');
    label.setAttribute('role', 'alert');
    connection.actions.append(disconnect, label);
  }
  section.append(connection.card);
  moduleBody.replaceChildren(section);
}

async function renderRepositories(signal) {
  const message = node('p', 'module-load');
  message.setAttribute('role', 'status');
  if (!githubConnection) {
    connectNotice(moduleBody);
    return;
  }
  if (githubConfigured) moduleActions.append(link('Reconnect GitHub', githubConnectPath));
  const search = node('input');
  search.type = 'search';
  search.placeholder = 'Search repositories…';
  search.setAttribute('aria-label', 'Search repositories');
  const toolbar = node('div', 'module-toolbar');
  toolbar.append(search);
  const results = node('div', 'module-list');
  const progress = node('div', 'module-load');
  progress.setAttribute('role', 'status');
  moduleBody.replaceChildren(toolbar, message, results, progress);
  const repositories = new Map();
  let nextPage = 1;
  let loading = true;
  let selectionInFlight = false;

  function filter() {
    const query = search.value.trim().toLowerCase();
    const resultsList = [...repositories.values()].filter(repo => [repo.full_name, repo.description, repo.language]
      .some(value => value?.toLowerCase().includes(query)));
    results.replaceChildren();
    for (const repo of resultsList) {
      const item = row(repo.full_name, repo.description,
        [repo.visibility, repo.language || 'Language unspecified', repo.default_branch || 'Default branch unspecified']);
      const selected = sameRepository(repo, selectedRepository);
      const pick = control(selected ? 'Selected' : 'Select repository', async () => {
        if (selectionInFlight) return;
        selectionInFlight = true;
        pick.disabled = true;
        message.textContent = 'Selecting ' + repo.full_name + '…';
        try {
          await saveRepository(repo);
          if (!signal.aborted) navigateWorkspace('issues');
        } catch (error) {
          if (!signal.aborted) message.textContent = error.message;
        } finally {
          pick.disabled = false;
          selectionInFlight = false;
        }
      });
      pick.disabled = selected;
      item.actions.append(pick);
      if (selected) item.actions.append(control('Open issues', () => navigateWorkspace('issues')));
      results.append(item.card);
    }
    if (!resultsList.length && !loading) notice(results, repositories.size ? 'No matching repositories.' : 'No repositories are accessible to this GitHub account.');
  }

  async function load() {
    loading = true;
    progress.textContent = 'Loading repositories from GitHub…';
    try {
      while (nextPage && !signal.aborted) {
        const data = await loadRepositoryPage(nextPage, signal);
        if (signal.aborted) return;
        for (const repo of data.items) repositories.set(repo.id, repo);
        nextPage = data.has_more ? nextPage + 1 : 0;
        filter();
      }
      progress.replaceChildren();
      loading = false;
      filter();
    } catch (error) {
      if (!signal.aborted) githubFailure(progress, error, load);
    }
  }

  search.addEventListener('input', filter);
  await load();
}

function renderIssues(signal) {
  if (!selectedRepository) {
    notice(moduleBody, 'Choose a repository to view and triage its issues.');
    moduleBody.firstChild.append(control('Choose repository', () => navigateWorkspace('repos')));
    return;
  }
  const repo = selectedRepository;
  moduleActions.append(control('Change repository', () => navigateWorkspace('repos')));
  const toolbar = node('form', 'module-toolbar');
  const search = node('input');
  search.type = 'search';
  search.maxLength = 150;
  search.placeholder = 'Search issues by text or number…';
  search.setAttribute('aria-label', 'Search issues');
  const filter = node('select', 'issue-state');
  filter.setAttribute('aria-label', 'Issue state');
  for (const [value, label] of [['all', 'All states'], ['open', 'Open'], ['closed', 'Closed']]) {
    const option = node('option', null, label);
    option.value = value;
    filter.append(option);
  }
  const submit = node('button', 'module-control', 'Search');
  submit.type = 'submit';
  toolbar.append(search, filter, submit);
  const repoName = node('p', 'module-meta', repo.full_name);
  const results = node('div', 'module-list');
  const progress = node('div', 'module-load');
  progress.setAttribute('role', 'status');
  moduleBody.replaceChildren(repoName, toolbar, results, progress);
  let issueRequest;

  function appendIssue(issue) {
    const item = row('#' + issue.number + ' ' + issue.title, null,
      [node('span', issue.state === 'closed' ? 'pill review' : 'pill', issue.state === 'closed' ? 'Closed' : 'Open'),
        issue.author ? '@' + issue.author : 'Unknown author', dateText(issue.created_at),
        ...issue.labels.map(label => node('span', 'tag', label))]);
    const result = node('div', 'module-detail');
    const href = 'https://github.com/' + repo.owner + '/' + repo.repo + '/issues/' + issue.number;
    const triage = control('Triage', async () => {
      triage.disabled = true;
      activeIssue = {owner: repo.owner, repo: repo.repo, issue_number: issue.number, title: issue.title};
      updateIssueContext();
      notice(result, 'Reviewing the issue…');
      try {
        const data = await workspaceFetch(issuePath(repo) + '/' + issue.number + '/triage', {method: 'POST'});
        result.innerHTML = triageCard(data, href);
        showSnackbar('Reviewed issue #' + issue.number);
      } catch (error) {
        notice(result, error.message, () => triage.click(), true);
      } finally {
        triage.disabled = false;
      }
    });
    item.actions.append(link('View on GitHub', href, true), triage);
    if (issue.state === 'open') item.actions.append(control('Request fix', () => openFixDialog(repo, issue.number)));
    item.card.append(result);
    results.append(item.card);
  }

  async function load(page = 1) {
    issueRequest?.abort();
    issueRequest = new AbortController();
    const requestSignal = AbortSignal.any([signal, issueRequest.signal]);
    if (page === 1) results.replaceChildren();
    progress.textContent = 'Loading issues from GitHub…';
    try {
      const params = new URLSearchParams({page, state: filter.value, q: search.value.trim()});
      const data = await workspaceFetch(issuePath(repo) + '?' + params, {signal: requestSignal});
      if (requestSignal.aborted) return;
      if (!data.items.length && !data.has_more && !results.childElementCount) notice(results, 'No issues match these filters.');
      data.items.forEach(appendIssue);
      progress.replaceChildren();
      if (data.has_more) progress.append(control('Load more issues', () => load(page + 1)));
    } catch (error) {
      if (!requestSignal.aborted) githubFailure(progress, error, () => load(page));
    }
  }

  toolbar.addEventListener('submit', event => { event.preventDefault(); load(); });
  filter.addEventListener('change', () => load());
  search.addEventListener('search', () => { if (!search.value) load(); });
  load();
}

function openFixDialog(repo, number, prompt = '') {
  if (!githubConnection) {
    navigateWorkspace('repos');
    return;
  }
  const dialog = node('dialog', 'module-dialog');
  const title = node('h2', null, 'Request a Copilot fix');
  title.id = 'fix-dialog-title';
  dialog.setAttribute('aria-labelledby', title.id);
  const form = node('form');
  const textarea = node('textarea');
  textarea.required = true;
  textarea.minLength = 3;
  textarea.maxLength = 4000;
  textarea.rows = 4;
  textarea.value = prompt;
  textarea.setAttribute('aria-label', 'Describe the requested fix');
  const actions = node('div', 'module-row-actions');
  const submit = node('button', 'module-control', 'Send to Copilot');
  submit.type = 'submit';
  const cancel = control('Cancel', () => dialog.close());
  actions.append(submit, cancel);
  const feedback = node('p');
  feedback.setAttribute('role', 'status');
  form.append(node('p', null, repo.owner + '/' + repo.repo + ' #' + number + ' · Copilot can open a pull request for review.'),
    textarea, actions, feedback);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const description = textarea.value.trim();
    if (description.length < 3) {
      feedback.textContent = 'Describe the requested fix with at least three characters.';
      return;
    }
    submit.disabled = true;
    cancel.disabled = true;
    feedback.textContent = 'Sending the fix request…';
    try {
      await workspaceFetch(issuePath(repo) + '/' + number + '/fix', writeOptions('POST', {prompt: description}));
      dialog.close();
      navigateWorkspace('tasks');
      showSnackbar('Fix request sent for issue #' + number);
    } catch (error) {
      feedback.textContent = error.message;
      submit.disabled = false;
    } finally {
      cancel.disabled = false;
    }
  });
  dialog.addEventListener('cancel', event => { if (cancel.disabled) event.preventDefault(); });
  dialog.addEventListener('close', () => dialog.remove(), {once: true});
  dialog.append(title, form);
  document.body.append(dialog);
  dialog.showModal();
}

function taskRow(task) {
  const kind = task.kind === 'fix' ? 'Copilot fix' : 'Triage';
  const item = row(kind + ' · ' + task.repository + ' #' + task.issue_number, task.message,
    [statusPill(task.status), 'Created ' + dateText(task.created_at), 'Updated ' + dateText(task.updated_at)]);
  item.card.dataset.taskId = task.id;
  item.card.dataset.taskStatus = task.status;
  if (task.result?.pull_request_url) item.actions.append(link('Open pull request', task.result.pull_request_url, true));
  if (task.kind === 'fix' && task.provider_job && ['pending', 'running'].includes(task.status)) {
    const refresh = control('Check status', async () => {
      refresh.disabled = true;
      feedback.textContent = 'Checking GitHub…';
      try {
        const updated = await workspaceFetch('/api/tasks/' + task.id + '/refresh', {method: 'POST'});
        item.card.replaceWith(taskRow(updated));
      } catch (error) {
        feedback.textContent = error.message;
        refresh.disabled = false;
      }
    });
    const feedback = node('span', 'module-meta');
    feedback.setAttribute('role', 'status');
    item.actions.append(refresh, feedback);
  }
  if (task.kind === 'triage' && task.result) {
    const details = node('details', 'module-detail');
    details.append(node('summary', null, 'View triage result'));
    const result = node('div');
    result.innerHTML = triageCard(task.result, 'https://github.com/' + task.repository + '/issues/' + task.issue_number);
    details.append(result);
    item.card.append(details);
  }
  return item.card;
}

function activityRow(event) {
  const names = {repository_selected: 'Repository selected', triage_requested: 'Triage requested',
    fix_requested: 'Copilot fix requested', task_result: 'Task ' + (event.status || 'updated')};
  const repository = event.repository + (event.issue_number ? ' #' + event.issue_number : '');
  return row(names[event.event] || 'Workspace activity', repository, [dateText(event.created_at)]).card;
}

async function renderHistory(view, signal) {
  const isTasks = view === 'tasks';
  const results = node('div', 'module-list');
  const progress = node('div', 'module-load');
  progress.setAttribute('role', 'status');
  moduleBody.replaceChildren(results, progress);
  moduleActions.append(control('Refresh history', () => load()));
  let version = 0;

  async function load(page = 1) {
    const request = ++version;
    if (page === 1) results.replaceChildren();
    progress.textContent = 'Loading history…';
    try {
      const historyPage = await workspaceFetch('/api/' + view + '?page=' + page, {signal});
      if (signal.aborted || request !== version) return;
      historyPage.items.forEach(entry => results.append(isTasks ? taskRow(entry) : activityRow(entry)));
      if (!results.childElementCount) notice(results, isTasks ? 'No triage or fix tasks yet.' : 'No activity yet.');
      progress.replaceChildren();
      if (historyPage.has_more) progress.append(control('Load more', () => load(page + 1)));
    } catch (error) {
      if (!signal.aborted && request === version) notice(progress, error.message, () => load(page), true);
    }
  }

  await load();
  if (!isTasks || signal.aborted) return;
  const stopped = new Set();
  let timer;
  async function poll() {
    try {
      if (document.hidden || !results.querySelector('[data-task-status="pending"], [data-task-status="running"]')) return;
      const {items} = await workspaceFetch('/api/tasks', {signal});
      const active = items.filter(task => ['pending', 'running'].includes(task.status) && task.provider_job && !stopped.has(task.id)).slice(0, 4);
      await Promise.all(active.map(async task => {
        try {
          const refreshed = await workspaceFetch('/api/tasks/' + task.id + '/refresh', {method: 'POST', signal});
          Object.assign(task, refreshed);
        } catch {
          stopped.add(task.id);
        }
      }));
      if (signal.aborted) return;
      for (const task of items) {
        const card = results.querySelector('[data-task-id="' + task.id + '"]');
        if (card && card.dataset.taskStatus !== task.status && !card.contains(document.activeElement)) card.replaceWith(taskRow(task));
      }
    } catch {
      // The explicit refresh controls remain available after a background failure.
    } finally {
      if (!signal.aborted) timer = setTimeout(poll, 15000);
    }
  }
  timer = setTimeout(poll, 15000);
  signal.addEventListener('abort', () => clearTimeout(timer), {once: true});
}

async function refreshRecentTasks() {
  const request = ++recentRequest;
  try {
    const data = await workspaceFetch('/api/tasks');
    if (request !== recentRequest) return;
    taskList.replaceChildren();
    for (const task of data.items.slice(0, 4)) {
      const label = (task.kind === 'fix' ? 'Copilot fix' : 'Triage') + ' · ' + task.repository + ' #' + task.issue_number;
      const button = control('', () => navigateWorkspace('tasks'), 'task-row');
      button.append(node('span', 'task-status', '✦'), node('span', 'task-name', label), statusPill(task.status),
        node('span', 'task-time', new Date(task.created_at).toLocaleDateString()));
      taskList.append(button);
    }
    if (!data.items.length) taskList.append(node('div', 'task-empty', 'No triage or fix tasks yet.'));
  } catch (error) {
    if (request === recentRequest) notice(taskList, error.message, refreshRecentTasks, true);
  }
}

async function synchronizeSelection() {
  if (document.hidden) return;
  const previousRepo = selectedRepository?.id;
  const previousLogin = githubConnection?.login;
  try {
    await loadWorkspaceState();
    if (previousRepo !== selectedRepository?.id || previousLogin !== githubConnection?.login) {
      if (['issues', 'repos', 'settings', 'agents'].includes(activeView)) renderWorkspaceView();
    }
  } catch {
    document.getElementById('githubSidebarStatus').textContent = 'Connection status unavailable';
  }
}

selectionChannel?.addEventListener('message', synchronizeSelection);
const oauthStatus = document.getElementById('workspaceOauthStatus');
const oauthResult = new URLSearchParams(location.search).get('github');
if (Object.hasOwn(githubMessages, oauthResult)) {
  oauthStatus.hidden = false;
  notice(oauthStatus, githubMessages[oauthResult], null, true);
  if (['token-missing', 'token-invalid', 'limited-scope'].includes(oauthResult)) {
    oauthStatus.firstChild.append(link('Reconnect GitHub', githubConnectPath));
  }
  oauthStatus.firstChild.append(control('Dismiss', () => {oauthStatus.hidden = true;}));
  history.replaceState({}, '', location.pathname);
}
window.addEventListener('focus', synchronizeSelection);
window.addEventListener('pageshow', event => { if (event.persisted) window.location.reload(); });
window.addEventListener('popstate', () => navigateWorkspace(fromLocation(), {replace: true}));
document.querySelectorAll('[data-nav]').forEach(button => button.addEventListener('click', () => navigateWorkspace(button.dataset.nav)));
repositoryPicker.addEventListener('click', () => {
  if (repositoryDropdown.hidden) openRepositoryDropdown();
  else closeRepositoryDropdown();
});
document.getElementById('browseRepositories').addEventListener('click', () => navigateWorkspace('repos'));
contextToggle.addEventListener('click', () => {
  closeRepositoryDropdown();
  setContextOpen(!contextRail.classList.contains('is-open'), true);
});
document.getElementById('contextClose').addEventListener('click', () => setContextOpen(false, true));
document.addEventListener('pointerdown', event => {
  if (!repositoryDropdown.hidden && !event.target.closest('.repository-control')) closeRepositoryDropdown();
});
document.addEventListener('focusin', event => {
  if (!repositoryDropdown.hidden && !event.target.closest('.repository-control')) closeRepositoryDropdown();
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  if (!repositoryDropdown.hidden) closeRepositoryDropdown({restoreFocus: true});
  else if (contextRail.classList.contains('is-open')) setContextOpen(false, true);
});
snackbarDismiss.addEventListener('click', dismissSnackbar);
snackbar.addEventListener('focusin', () => clearTimeout(snackbarTimer));
snackbar.addEventListener('focusout', scheduleSnackbarDismissal);
snackbar.addEventListener('pointerenter', () => clearTimeout(snackbarTimer));
snackbar.addEventListener('pointerleave', scheduleSnackbarDismissal);
document.getElementById('githubSidebarButton').addEventListener('click', () => navigateWorkspace(githubConnection ? 'settings' : 'repos'));
navigateWorkspace(fromLocation(), {replace: true, focus: false});
if (activeView === 'home' || activeView === 'tasks' || activeView === 'activity') synchronizeSelection();

# IssuePilot AI

IssuePilot AI is an AI-powered GitHub issue management tool that helps developers understand, analyze, and manage repository issues more efficiently.

The idea behind this project is to reduce the time developers spend manually reviewing GitHub issues. It uses large language models to analyze issue descriptions, identify problems, suggest possible solutions, and assist developers with issue resolution.

## Features

- Sign in with Google or GitHub using Supabase Authentication.
- Fetch and analyze GitHub repository issues.
- AI-powered issue classification and analysis.
- Generate possible solutions for reported issues.
- NVIDIA AI and Groq integration for AI-generated responses.
- Fallback mechanism when the primary AI provider fails.
- GitHub MCP integration.
- Support for delegating explicit fix requests to GitHub Copilot.
- Responsive user interface.

## Tech Stack

### Frontend

- HTML
- CSS
- JavaScript

### Backend

- Python
- FastAPI
- Uvicorn
- Pydantic
- HTTPX

### AI and Integrations

- NVIDIA AI API
- Groq API
- GitHub REST API
- GitHub MCP Server
- GitHub Copilot

### Authentication

- Supabase Authentication
- Google OAuth 2.0

### Deployment

- Vercel

## How It Works

1. The user signs in with Google, GitHub, or email.
2. The user provides GitHub repository or issue details.
3. The backend retrieves the relevant issue information.
4. The AI model analyzes the issue and generates suggestions.
5. If the primary AI provider fails, the backend attempts to use the configured fallback provider.
6. The generated response is displayed on the frontend.
7. Explicit fix requests can be delegated to GitHub Copilot through GitHub MCP, subject to the required permissions.

## Getting Started

### Run locally

Run these commands from the repository root. FastAPI serves the existing HTML, CSS, and JavaScript under `app/static`.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`. Create a root `.env` using `.env.example` as a reference. Set `APP_ENV=development` to enable the interactive API docs.

### Account and GitHub connections

| Variables | Configuration |
| --- | --- |
| `SESSION_SECRET` | Stable secret, at least 32 characters. Generate one with `openssl rand -hex 32`. |
| `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `APP_BASE_URL` | App sign-in. Use the public HTTPS origin on Vercel and the exact origin you browse locally. Allow that origin followed by `/auth/supabase/callback` in Supabase Authentication. |
| `GITHUB_TOKEN_ENCRYPTION_KEY` | Stable Fernet key generated with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Existing connections need to reconnect if this key changes. |
| `WORKSPACE_DATABASE_URL` | A PostgreSQL connection string on Vercel or Render. Use an application-owned database or schema with permission to create the workspace tables on first use. Local development defaults to `issuepilot-workspace.db`. |
| `GITHUB_MCP_URL` | Optional trusted MCP server that enables the Copilot toolset and accepts the connected user's GitHub OAuth token. Copilot eligibility, repository write access, and organization policies still apply. |
| `NVIDIA_API_KEY`, `NVIDIA_MODEL`, `GROQ_API_KEY`, `GROQ_MODEL` | AI provider settings for triage and chat. |

For a Supabase session pooler, use `sslmode=verify-full&sslrootcert=system` in `WORKSPACE_DATABASE_URL`. IssuePilot uses the bundled [Supabase PostgreSQL CA](https://supabase.com/docs/guides/platform/ssl-enforcement) for that setting on Supabase pooler hosts. An explicit certificate path is also supported.

For Google and GitHub sign-in through Supabase, configure both providers in **Supabase → Authentication → Sign In / Providers** with their matching OAuth client IDs and secrets. Copy each provider's **Callback URL** from Supabase. For a hosted project it has the form `https://<project-ref>.supabase.co/auth/v1/callback`. Register that URL in **Google Auth Platform → Clients → Authorized redirect URIs** and in **GitHub → Settings → Developer settings → OAuth Apps → Authorization callback URL**.

Under **Supabase → Authentication → URL Configuration**, set **Site URL** to the production IssuePilot origin. Add each IssuePilot callback to **Redirect URLs**, such as `https://issuepilot-ai.vercel.app/auth/supabase/callback` and `http://127.0.0.1:8000/auth/supabase/callback`. Start sign-in on the origin in `APP_BASE_URL` so the browser returns with the cookie needed to finish sign-in. Local IssuePilot runs that use hosted Supabase share the hosted Supabase provider callback.

If Google shows `redirect_uri_mismatch`, open Google Auth Platform → Clients and edit the Web application client whose ID is configured in Supabase. Copy the exact **Callback URL** from the Supabase Google provider into that client’s **Authorized redirect URIs**. The production IssuePilot redirect currently sends `https://kwyeyqhcbnthwhavlozl.supabase.co/auth/v1/callback` to Google. If Google shows `access_denied` while the app is in Testing, check the Google Auth Platform audience and test users. [Google OAuth error reference](https://developers.google.com/identity/protocols/oauth2/web-server#authorization-errors)

New passwords need at least eight characters, including uppercase and lowercase letters, a number, and a symbol. Set the hosted Supabase Auth minimum to eight so it accepts passwords that meet the app’s policy.

Supabase's built-in email service limits confirmation emails to two per hour across the project. Configure [custom SMTP](https://supabase.com/docs/guides/auth/auth-smtp) for production signup volume. For request limits shared by server-side sign-ins, [enable end-user IP forwarding](https://supabase.com/docs/guides/auth/rate-limits/ip-forwarding) and set a server-only `SUPABASE_SECRET_KEY` from that same project. IssuePilot uses the platform-supplied client address on Vercel and the ASGI client address elsewhere.

Deployments that run without Supabase can still use direct Google sign-in. For those deployments, set the optional `GOOGLE_*` variables and register the exact `GOOGLE_REDIRECT_URI` ending in `/auth/google/callback` with that Google OAuth client.

**Continue with GitHub** signs in and authorizes the workspace in one flow. **Connect GitHub** from an existing session requires Supabase to return that same account. The app requests the `repo` scope, encrypts the GitHub provider token in the workspace database, and uses it for GitHub reads and Copilot requests. Reconnect if GitHub revokes a token. Organization approval and SSO controls still apply.

### Vercel

Deploy the repository root as a FastAPI project. Set `APP_BASE_URL=https://issuepilot-ai.vercel.app` for Production and use the canonical `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` names. OAuth client credentials for both providers are managed in Supabase. Deploy again after changing Vercel environment variables. For Preview sign-in, set `APP_BASE_URL` to a stable Preview origin and add its exact callback to Supabase. Triage and Copilot submission run within the request for up to 45 seconds, so enable Fluid Compute or configure a function duration that exceeds that budget. The Tasks view can check Copilot progress independently of the submission request.

Run backend tests with `python -m pytest -q`.

Run the frontend smoke test in Chromium with Node.js 22 or later.

```bash
npm install --no-save --package-lock=false playwright
npx playwright install chromium --only-shell
node --test tests/frontend/workspace.test.cjs
```

## API Documentation

The backend provides interactive API documentation through
FastAPI Swagger UI.

```text
http://localhost:8000/docs
```

This can be used to test API endpoints and inspect request
and response formats.

## Security

- API keys are managed through environment variables.
- Google OAuth credentials are configured through Supabase.
- Sensitive credentials should not be committed to GitHub.
- GitHub tokens should only have the permissions required
  by the application.
- The Supabase service-role key must never be exposed
  in the frontend.

## Future Improvements

- Automatic issue prioritization.
- Duplicate issue detection.
- Support for multiple repositories.
- Repository analytics dashboard.
- Improved AI response evaluation.
- Automated issue labeling.
- Support for additional AI providers.

## What I Learned

While developing this project, I gained practical experience
in building full-stack applications, developing REST APIs,
integrating large language models, handling API failures,
managing authentication, and working with GitHub APIs.

This project also helped me understand how AI can be
integrated into real-world software development workflows.

## Contributing

Suggestions, bug reports, and contributions are welcome.

Feel free to open an issue or submit a pull request.

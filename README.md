# IssuePilot AI

IssuePilot AI is an AI-powered GitHub issue management tool that helps developers understand, analyze, and manage repository issues more efficiently.

The idea behind this project is to reduce the time developers spend manually reviewing GitHub issues. It uses large language models to analyze issue descriptions, identify problems, suggest possible solutions, and assist developers with issue resolution.

## Features

- Sign in with Google using Supabase Authentication.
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

- React.js
- Vite
- JavaScript
- CSS
- Axios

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

1. The user signs in using their Google account.
2. The user provides GitHub repository or issue details.
3. The backend retrieves the relevant issue information.
4. The AI model analyzes the issue and generates suggestions.
5. If the primary AI provider fails, the backend attempts to use the configured fallback provider.
6. The generated response is displayed on the frontend.
7. Explicit fix requests can be delegated to GitHub Copilot through GitHub MCP, subject to the required permissions.

## Getting Started

### Prerequisites

Before running the project, make sure the following are installed:

- Python 3.11 or above
- Node.js
- npm
- Git

You will also need:

- GitHub Personal Access Token
- NVIDIA API Key
- Groq API Key (if using the fallback provider)
- Supabase project
- Google OAuth credentials

## Installation

### 1. Clone the Repository

```bash
git clone <repository-url>
cd IssuePilot_AI
```

### 2. Backend Setup

Navigate to the backend directory.

```bash
cd backend
```

Create a virtual environment.

```bash
python3 -m venv .venv
```

Activate the virtual environment.

Linux / macOS:

```bash
source .venv/bin/activate
```

Windows:

```bash
.venv\Scripts\activate
```

Install the required Python packages.

```bash
pip install -r requirements.txt
```

### 3. Backend Environment Variables

Create a `.env` file inside the backend directory.

```env
APP_NAME=IssuePilot AI
APP_ENV=development

NVIDIA_API_KEY=your_nvidia_api_key
NVIDIA_MODEL=your_nvidia_model

GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=your_groq_model

GITHUB_TOKEN=your_github_token
GITHUB_MCP_URL=your_github_mcp_url
```

Refer to `.env.example` for the complete configuration.

### 4. Run the Backend

```bash
uvicorn app.main:app --reload
```

The backend will run at:

```text
http://localhost:8000
```

FastAPI Swagger documentation is available at:

```text
http://localhost:8000/docs
```

### 5. Frontend Setup

Open a new terminal and navigate to the frontend directory.

```bash
cd frontend
```

Install the required dependencies.

```bash
npm install
```

### 6. Supabase Authentication Environment Variables

For local development, set these in the repository root `.env`. For Vercel, set them in the project's **Production** environment and redeploy.

```env
SUPABASE_URL=your_supabase_project_url
SUPABASE_PUBLISHABLE_KEY=your_sb_publishable_key
APP_BASE_URL=http://localhost:8000
SESSION_SECRET=your_session_secret_of_at_least_32_characters
```

On Vercel, use the public HTTPS site origin for `APP_BASE_URL`. Add that origin with `/auth/supabase/callback` appended to the allowed redirect URLs in Supabase Authentication. The backend reads the unprefixed variable names shown above. Generate the session secret with `openssl rand -hex 32` when setting up a new deployment.

### 7. Configure Google Authentication

1. Create a project in Google Cloud Console.
2. Create OAuth 2.0 credentials for a web application.
3. Copy the Supabase callback URL into the authorized redirect URIs.
4. Open the Supabase Authentication settings.
5. Enable Google as an authentication provider.
6. Enter the Google Client ID and Client Secret.
7. Configure the frontend URL and callback path under the
   allowed redirect URLs.

### 8. Run the Frontend

```bash
npm run dev
```

Open the application in your browser.

```text
http://localhost:5173
```

Make sure both the frontend and backend servers are running
before using the application.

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

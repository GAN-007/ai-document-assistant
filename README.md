AI Document Assistant
A full-stack web application for uploading, processing, and enhancing documents using AI-powered suggestions.
Overview
The AI Document Assistant allows users to:

Upload various file types (PDF, DOCX, TXT, Excel, CSV, SQL, ZIP, RAR).
View original and improved document versions side by side.
Accept or reject AI-generated suggestions using Llama3.1, Llama2, or T5 models.
Customize the UI with settings (dark mode, auto-save, notifications, export formats).
Enjoy 3D animations for visual appeal.
Authenticate securely with JWT.

Tech Stack

Frontend: React 18, Tailwind CSS, Three.js, Axios, Jest, Vite
Backend: FastAPI, SQLAlchemy, PyPDF2, python-docx, pandas, JWT, Pytest
AI Models: Llama3.1, Llama2 (Ollama), T5 (Hugging Face Transformers)
Database: SQLite
Deployment: Docker (optional)

Directory Structure
ai-document-assistant/
├── backend/              # FastAPI backend
├── frontend/             # React frontend
├── docker-compose.yml    # Docker configuration
├── setup_and_run.sh      # Bash script to install and run
├── .gitignore            # Git ignore rules
└── README.md             # This documentation

Prerequisites

Bash: Available on Linux, macOS, or Windows (via WSL, Git Bash, or Cygwin)
Node.js: >=16
Python: >=3.8
Ollama: Optional, for Llama3.1 and Llama2 models
Docker: Optional, for containerized deployment

Installation and Running

Clone the repository:git clone https://github.com/GAN-007/ai-document-assistant
cd ai-document-assistant


Make the setup script executable (Linux/macOS):chmod +x setup_and_run.sh
(Windows) : bash ./setup_and_run.sh

Run the setup script:./setup_and_run.sh

Or with custom ports:./setup_and_run.sh --backend-port 8080 --frontend-port 3001


Access the application:
Frontend: http://localhost:<frontend-port>
Backend API: http://localhost:<backend-port>



Running with Docker

Ensure Docker and Docker Compose are installed.
Run:docker-compose up --build


Access the frontend at http://localhost:3000 and backend at http://localhost:8000.

Testing

Backend tests: cd backend && pytest
Frontend tests: cd frontend && npm test

Usage

Run the setup script or Docker.
Log in using the demo account (email: demo@example.com, password: password).
Upload a document to view improvements and suggestions.
Customize settings, save, or export the document.

License
Licensed under the MIT License by George Nyamema © 2025

## Secure Document Intelligence Copilot (offline RAG)

The additive local copilot provides tenant-isolated document retrieval, BM25 + dense LSA and reranking, exact source citations, abstention, conflict review, authentication and a browser dashboard. It has no dependency on a paid API or the original editor's heavyweight generation models.

Run it independently on port 8081 from the repository root:

```sh
pip install -r rag_copilot/requirements.txt
python -m uvicorn rag_copilot.app:app --host 127.0.0.1 --port 8081
```

See [copilot documentation and reproduced 200-query benchmark](rag_copilot/README.md) for setup, limitations, metrics and tests. Existing document editor functionality is retained; configure a unique persistent `JWT_SECRET` for legacy multi-worker or restarted sessions.

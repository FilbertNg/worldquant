# WorldQuant Miner - Upgrade & Scaling Plan

This document outlines the theoretical approaches and architectural plans for upgrading the WorldQuant Miner system.

---

## 1. Dynamic Operator Grabbing (Web Scraping Approach)

### Feasibility & Concept
Since WorldQuant BRAIN does not provide an open, unauthenticated API endpoint for system operators, the only way to dynamically fetch the valid list of operations is to scrape the authenticated WorldQuant BRAIN web platform (specifically the "Learn" or "Data and Operators" dashboard).

**Theoretical Approach:**
1. **Headless Browser Setup**: Use a library like `Playwright` or `Selenium` to spin up a headless Chromium instance.
2. **Automated Login**: Programmatically submit your WorldQuant BRAIN credentials.
3. **Network Interception / DOM Parsing**: 
   - **Preferred**: Intercept the background XHR/JSON requests that the UI makes to populate the operator list.
   - **Fallback**: Parse the HTML DOM (using CSS selectors) of the operator documentation page.
4. **Caching**: Store these extracted operators in your local PostgreSQL database to be used by the `translation` and `review` nodes.

### Infrastructure & Engineering Constraints
While theoretically possible, scraping a highly-secured financial platform introduces massive infrastructure overhead:

1. **Bot Protection (WAFs)**: WorldQuant likely uses Cloudflare, DataDome, or AWS WAF. These systems detect headless browsers and block them or serve CAPTCHAs. You would need residential proxies and stealth-browser plugins to bypass this.
2. **MFA (Multi-Factor Authentication)**: If your account requires 2FA or email verification upon new logins, the automation loop breaks completely unless you engineer an email-parsing or OTP webhook.
3. **Session Management**: You must securely persist session cookies/tokens to minimize login attempts (preventing account lockouts).
4. **UI/API Volatility**: DOM scraping is incredibly brittle. If WorldQuant updates a CSS class or an API route name, your entire backend fails.
5. **Resource Consumption**: Running headless Chromium inside a Docker container takes significant memory and CPU, which will slow down the rest of your LangGraph workflows.

**Recommendation:**
Given the constraints, **do not build an automated scraper for the operators**. The list of WQ operators is very static (they rarely add new mathematical base functions). A far better engineering choice is to do a **one-time manual extraction** of the operators from the documentation and maintain them in a config file or DB table, updating it manually every few months.

---

## 2. Knowledge RAG Implementation (PDFs & Web Links)

To make the `ideation_node` smarter, we can inject real financial research (PDFs and URLs) into the agent's context using a Retrieval-Augmented Generation (RAG) pipeline. 

### Architecture Plan

#### A. Ingestion Layer (New APIs)
We need to expose new endpoints in `backend/main.py` that the user can use to upload context.
- **`POST /knowledge/upload-pdf`**: Accepts `multipart/form-data`. We will use a library like `PyMuPDF` (`fitz`) or `pdfplumber` to extract raw text strings from the document.
- **`POST /knowledge/add-url`**: Accepts a URL string. We will use `BeautifulSoup4` or `Trafilatura` to download the webpage and strip away HTML tags, ads, and navbars.

#### B. Processing & Embedding Layer
Once the text is extracted:
1. **Chunking**: Financial papers are too large for an LLM context window. Pass the text through `langchain.text_splitter.RecursiveCharacterTextSplitter` (e.g., chunk size of 1000 characters with 200 characters overlap).
2. **Embedding**: Pass each chunk through your existing `generate_embedding()` function.
3. **Database Storage**: Create a new SQLAlchemy model in `backend/models.py` called `KnowledgeDocument`.
   - Columns: `id`, `source_name` (filename or URL), `content` (text chunk), `embedding` (pgvector).

#### C. Orchestrator Integration
Update the LangGraph state machine in `backend/orchestrator.py`:

1. **New State Variable**: Add `knowledge_context: list[str]` to the `AgentState`.
2. **Knowledge Retrieval Node**: Create a new node (e.g., `knowledge_rag_node`) right before the `ideation_node`. It takes the user's `prompt`, embeds it, and runs a vector similarity search via `pgvector` on the `KnowledgeDocument` table to pull the top 3-5 most relevant chunks of text.
3. **Prompt Injection**: Update the `ideation_node`'s System Prompt to include the retrieved knowledge.

*Example updated behavior inside `ideation_node`:*
> **System:** "You are a quantitative researcher. Base your hypotheses strictly on the following financial research excerpts:"
> **Context:** [Inject the retrieved chunked text here]
> **User:** "Formulate 3 hypotheses regarding moving average crossovers in the tech sector."

### Necessary Infrastructure Updates
To implement this in your next sprint, you will need to:
1. Update `backend/requirements.txt` with `pymupdf` (or `pypdf`), `beautifulsoup4`, and `requests`.
2. Create an Alembic migration (or adjust `dump_db.py`) to create the new `knowledge_documents` table with vector support.
3. (Optional) Add a simple React dropzone on your frontend to drag-and-drop PDFs.

"""Builds the two proposal PDFs for the Personal AI Chief-of-Staff agent.

Run:  .venv\\Scripts\\python.exe docs\\build_pdfs.py
Output: docs/proposal/01_Solution_Overview_Data_Security_Models.pdf
        docs/proposal/02_Technical_Architecture_Timeline_AWS_Cost.pdf
"""
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (KeepTogether, ListFlowable, ListItem, PageBreak,
                                Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

OUT = Path(__file__).parent / "proposal"
OUT.mkdir(parents=True, exist_ok=True)

NAVY = colors.HexColor("#14284B")
TEAL = colors.HexColor("#1F7A8C")
LIGHT = colors.HexColor("#EEF3F8")
AMBER = colors.HexColor("#FFF4E0")
RED = colors.HexColor("#FBE9E9")
GREEN = colors.HexColor("#E8F5EC")

ss = getSampleStyleSheet()
S = {
    "title": ParagraphStyle("title", parent=ss["Title"], textColor=NAVY, fontSize=22, leading=26, alignment=TA_LEFT),
    "sub": ParagraphStyle("sub", parent=ss["Normal"], textColor=TEAL, fontSize=12, leading=16, spaceAfter=10),
    "h1": ParagraphStyle("h1", parent=ss["Heading1"], textColor=NAVY, fontSize=15, leading=19, spaceBefore=12, spaceAfter=6),
    "h2": ParagraphStyle("h2", parent=ss["Heading2"], textColor=TEAL, fontSize=11.5, leading=15, spaceBefore=8, spaceAfter=4),
    "p": ParagraphStyle("p", parent=ss["Normal"], fontSize=9.5, leading=13, spaceAfter=5),
    "small": ParagraphStyle("small", parent=ss["Normal"], fontSize=8, leading=10.5, textColor=colors.HexColor("#444444")),
    "cell": ParagraphStyle("cell", parent=ss["Normal"], fontSize=8.3, leading=10.5),
    "cellb": ParagraphStyle("cellb", parent=ss["Normal"], fontSize=8.3, leading=10.5, fontName="Helvetica-Bold"),
    "head": ParagraphStyle("head", parent=ss["Normal"], fontSize=8.5, leading=10.5, fontName="Helvetica-Bold", textColor=colors.white),
    "callout": ParagraphStyle("callout", parent=ss["Normal"], fontSize=9.5, leading=13),
}


def P(text, style="p"):
    return Paragraph(text, S[style])


def bullets(items, style="p"):
    return ListFlowable(
        [ListItem(Paragraph(i, S[style]), leftIndent=12, value="•") for i in items],
        bulletType="bullet", start="•", leftIndent=12, bulletFontSize=8,
    )


def table(rows, widths, zebra=True, first_col_bold=True, row_colors=None):
    data = [[Paragraph(str(c), S["head"]) for c in rows[0]]]
    for r in rows[1:]:
        data.append([Paragraph(str(c), S["cellb"] if (j == 0 and first_col_bold) else S["cell"])
                     for j, c in enumerate(r)])
    t = Table(data, colWidths=[w * inch for w in widths], repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C8D2DC")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if zebra:
        for i in range(1, len(data)):
            if i % 2 == 0:
                style.append(("BACKGROUND", (0, i), (-1, i), LIGHT))
    for i, c in (row_colors or {}).items():
        style.append(("BACKGROUND", (0, i), (-1, i), c))
    t.setStyle(TableStyle(style))
    return t


def callout(text, bg=AMBER):
    t = Table([[Paragraph(text, S["callout"])]], colWidths=[7.0 * inch])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg),
        ("BOX", (0, 0), (-1, -1), 0.6, TEAL),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


def footer_factory(label):
    def _footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(TEAL)
        canvas.line(0.75 * inch, 0.6 * inch, 7.75 * inch, 0.6 * inch)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#555555"))
        canvas.drawString(0.75 * inch, 0.42 * inch, f"{label}  |  CONFIDENTIAL - prepared for the principal only")
        canvas.drawRightString(7.75 * inch, 0.42 * inch, f"Page {doc.page}")
        canvas.restoreState()
    return _footer


def build(path, label, story):
    doc = SimpleDocTemplate(str(path), pagesize=LETTER, leftMargin=0.75 * inch, rightMargin=0.75 * inch,
                            topMargin=0.7 * inch, bottomMargin=0.8 * inch, title=label, author="Personal AI project")
    f = footer_factory(label)
    doc.build(story, onFirstPage=f, onLaterPages=f)
    print("wrote", path)


# =====================================================================================
# PDF 1 - Solution overview: what is needed, confidentiality, logins, models, risks
# =====================================================================================
def pdf1():
    s = []
    s += [P("Personal AI Chief-of-Staff", "title"),
          P("Document 1 of 2 - Solution Overview: what each capability needs, data confidentiality, "
            "external logins, model choice and risk areas", "sub"),
          P("Version 1.0 - December 2026 - Draft for review", "small"), Spacer(1, 8)]

    s.append(callout(
        "<b>Short answers to your three questions</b><br/>"
        "<b>1. Platform, model, data and credentials:</b> Runs in <b>your own AWS account</b> (US region). The model is "
        "<b>Anthropic Claude through Amazon Bedrock</b>, so prompts stay inside AWS and are not used to train models. We use "
        "three Claude tiers: Opus 5.5 for judgment and writing, Sonnet 5.5 for research briefs, and Haiku 5.5 for cheap "
        "sorting. Your data sits in an encrypted PostgreSQL database and an S3 bucket, each with its own encryption key. "
        "Every external login uses OAuth with the smallest permission (read-only or draft-only), so you can revoke it in "
        "one click from your Google, Microsoft or Zoom account page. "
        "AWS Secrets Manager holds the tokens, and one kill switch turns off every integration.<br/>"
        "<b>2. Text, email or app:</b> All three. Morning reports and briefs go by <b>email</b>. Short alerts and "
        "ready-to-send occasion messages go by <b>text (SMS)</b>. Approvals, the book and history live in a private "
        "<b>web app</b> that works on your phone (see section 3).<br/>"
        "<b>3. Phase 1 timeline:</b> About <b>6 weeks</b> with one engineer: foundation, market digest, prospect brief, "
        "30-second generator and SI meeting aggregator. Phases 2 and 3 run about 3 more months. The book ghostwriter starts "
        "in parallel from week 4, because it depends mainly on interview time with you.", GREEN))

    # ---- Section 1
    s.append(P("1. What each capability needs", "h1"))
    s.append(P("For each capability: the inputs it needs from you, the outside services it reads, and whether it ever "
               "sends anything. Nothing is sent or acted on without your approval (ground rule 1)."))
    rows = [["Capability", "What it needs (inputs and sources)", "External access", "Output and approval"],
            ["Market and tech digest (P1)", "Your topic list (WealthTech, FinTech, AI, AWS, capital markets), your watchlist, and your competitor and prospect lists",
             "Public news, web search and RSS. No login.", "1-page email every day or week, with sources. Read-only, no approval needed."],
            ["Weekly StradIT accomplishments", "Team delivery data, broken out by manager or area",
             "<b>Read-only</b> access to Jira, Azure DevOps, GitHub or the status-report mailbox (your choice)", "Draft report goes to you; you forward it."],
            ["Daily weather and local", "3 locations: Parlin NJ, Wesley Chapel FL, NYC",
             "Free weather API (NWS or Open-Meteo, which include sunrise and sunset) and public event listings. No login.", "Morning email or SMS. Weekend events Fri, Sat and Sun."],
            ["Prospect intel brief (P1)", "Company name. Optional: your advisory offer catalog",
             "Web search and news. Optional: your Apollo or ZoomInfo seat", "1 page or less, ready in about 90 seconds, with sources and uncertainty flags."],
            ["Relationship radar", "Contact list (Pershing alumni, prospects, referrers) and last-contact dates",
             "<b>Read-only</b> email and calendar metadata (Gmail or Outlook). LinkedIn CSV export. Apollo or ZoomInfo job-change signals", "Personal note saved as an email <b>draft</b>; you press send."],
            ["Holiday and occasion memory", "Birthdays, anniversaries and preferences (you enter them or import contacts)",
             "Contacts (read-only)", "Ready-to-paste SMS to you. It never texts the contact directly."],
            ["SI meeting aggregator, talk-time and tone (P1)", "Meeting transcripts with speaker labels",
             "Zoom or Teams transcript (<b>read-only</b> recordings scope) or an uploaded file", "Post-meeting scorecard and advice log in the app or by email."],
            ["SI objection library", "Meeting transcripts and your corrections", "None beyond meetings", "Living playbook in the app."],
            ["Weekly stop-doing list", "Meeting minutes and recurring tasks", "None beyond meetings", "Weekly email."],
            ["Regret minimizer", "Meeting type, people and topic (you supply them)", "Curated leadership sources and web", "Pre-meeting 1-pager."],
            ["30-second generator (P1)", "Any deck, email or idea (upload or paste)", "None", "Pitch of 30 seconds or less (about 75 words)."],
            ["Contrarian lens", "A strategy recommendation", "None", "Counter-case and stress-test questions."],
            ["Book ghostwriter", "The 2 finished chapters, interview answers and outline",
             "None. Kept in an isolated, encrypted store", "Chapter drafts. You approve every chapter."],
            ]
    s.append(table(rows, [1.35, 2.15, 1.85, 1.65]))

    # ---- Section 2
    s.append(P("2. Data classification and confidentiality", "h1"))
    s.append(P("Data is placed in four tiers. The tier decides where the data is stored, who or what can read it, and "
               "whether it may be sent to the model."))
    rows = [["Tier", "Examples", "Storage and controls", "Sent to the LLM?"],
            ["T4 - Restricted", "Book manuscript, voice profile, interview answers",
             "Separate S3 bucket and DB schema with its <b>own KMS key</b>, versioned. Export to DOCX or Markdown at any time. Never shared across agents.",
             "Yes, only to the Ghostwriter agent, through Bedrock. Never used for training."],
            ["T3 - Confidential", "Meeting transcripts, advice log, relationship notes, client and prospect names, StradIT delivery data",
             "Encrypted RDS PostgreSQL and S3 (SSE-KMS). Retention: transcripts kept 90 days, then only the summary.",
             "Yes, through Bedrock, with the minimum excerpt needed."],
            ["T2 - Personal", "Birthdays, preferences, phone and email, locations",
             "Encrypted DB columns. Never placed in web-search queries.", "Only the fields the task needs."],
            ["T1 - Public", "News, weather, events, public company facts", "Cached in the database", "Yes"],
            ]
    s.append(table(rows, [1.15, 1.9, 2.4, 1.55], row_colors={1: RED, 2: AMBER}))
    s.append(Spacer(1, 4))
    s.append(bullets([
        "<b>No training on your data.</b> Amazon Bedrock does not use prompts or outputs to train models and does not share "
        "them with the model provider. Model invocation logging stays <b>off</b>. We keep our own audit log instead (below).",
        "<b>Data residency:</b> everything runs in one US AWS region (us-east-1), in your AWS account, under your billing.",
        "<b>Audit log (ground rule 3):</b> each agent run, tool call, data read, draft, approval and send is written to an "
        "append-only audit table, plus AWS CloudTrail. You can read it in the app.",
        "<b>Sources and uncertainty (ground rule 4):</b> every research output must cite links. Claims without a source are "
        "marked <i>[unverified]</i>, and if confidence is low the agent says it does not know.",
        "<b>Exportability (ground rule 5):</b> one-click export of the manuscript, outline, voice profile and all your "
        "records (ZIP of DOCX, Markdown and CSV).",
    ]))

    # ---- Section 3
    s.append(P("3. Delivery channels: text, email or app", "h1"))
    rows = [["Capability", "Email", "Text (SMS)", "App"],
            ["Market and tech digest", "Primary", "Headline alert (optional)", "Archive and search"],
            ["StradIT weekly report", "Primary", "-", "Archive"],
            ["Weather and local", "Primary", "Short version", "-"],
            ["Prospect intel brief", "Yes", "Request it by texting the company name", "Primary"],
            ["Relationship radar", "Draft in your mailbox", "Nudge", "Review list"],
            ["Occasion memory", "-", "<b>Primary</b> (copy and paste)", "Calendar of occasions"],
            ["SI meeting aggregator and coach", "Scorecard", "-", "Primary (trends)"],
            ["Objection library and stop-doing", "Weekly", "-", "Primary"],
            ["30-second, contrarian and regret tools", "Reply by email", "Reply by SMS", "Primary"],
            ["Book ghostwriter", "Chapter-ready notice", "-", "<b>Primary</b> (interviews, drafts, approvals)"],
            ]
    s.append(table(rows, [2.2, 1.4, 1.7, 1.7]))
    s.append(P("SMS from a US business number requires a one-time carrier registration (10DLC), which takes about 1 to 3 "
               "weeks, so we start it in week 1. The app is a private mobile web app (PWA) behind sign-in with "
               "multi-factor authentication, so there is no App Store review.", "small"))

    # ---- Section 4
    s.append(P("4. External logins and how they connect", "h1"))
    s.append(P("Rule: <b>least privilege, revocable at once.</b> We never store your passwords. Each service uses OAuth "
               "consent that you grant once and can revoke from the provider's security page. The tokens are held in AWS "
               "Secrets Manager and only the agent that needs a token can read it."))
    rows = [["Service", "Why", "Scope requested (minimum)", "How to revoke"],
            ["Google Workspace / Gmail or Microsoft 365", "Last-contact dates, saving drafts, calendar for meeting prep",
             "Read metadata, <b>compose drafts only (no send)</b>, read-only calendar", "Google Account &gt; Security &gt; Third-party access, or Microsoft My Apps &gt; Revoke"],
            ["Zoom / Microsoft Teams", "Meeting transcripts", "Read-only cloud recordings and transcripts", "App Marketplace &gt; Uninstall, or Entra admin"],
            ["Jira / Azure DevOps / GitHub", "StradIT accomplishments", "Read-only, limited to selected projects", "Revoke the token in the tool"],
            ["Apollo.io / ZoomInfo (optional)", "Job changes, funding, firmographics", "Your existing seat, read-only API key", "Rotate the key"],
            ["LinkedIn", "Network list", "<b>No API login.</b> Monthly CSV export that you download. (Scraping breaks LinkedIn terms.)", "Not applicable"],
            ["SMS provider (Twilio or AWS End User Messaging)", "Texts to you only", "Send only to your verified number", "Delete the key"],
            ["Weather, news and events", "Public data", "API key or none", "Not applicable"],
            ]
    s.append(table(rows, [1.5, 1.5, 2.2, 1.8]))
    s.append(callout("<b>Kill switch:</b> one button in the app (and one CLI command) disables every agent schedule, deletes "
                     "every stored OAuth token from Secrets Manager and stops outbound email and SMS. Your data stays in "
                     "place until you choose to export or delete it."))

    # ---- Section 5
    s.append(PageBreak())
    s.append(P("5. Which LLM models are best for this use case", "h1"))
    s.append(P("No single model is best for every task. We route each task to the cheapest model that meets its quality "
               "bar. All three run on Amazon Bedrock under the same security controls."))
    rows = [["Model", "Used for", "Why", "List price per 1M tokens (in / out)*"],
            ["<b>Claude Opus 5.5</b>", "Book ghostwriting and voice matching; SI meeting coaching and tone; contrarian lens; regret minimizer",
             "Best writing quality, long context (1M tokens holds the whole manuscript) and careful judgment", "$4 / $20"],
            ["<b>Claude Sonnet 5.5</b>", "Market digest; prospect brief (90-second target); relationship drafts; StradIT report; 30-second generator; objection library",
             "Strong research and summaries at half the Opus price, and faster", "$2 / $10"],
            ["<b>Claude Haiku 5.5</b>", "Sorting news, de-duplicating articles, detecting trigger events, weather text, tagging",
             "Very cheap for high-volume, simple steps", "$0.10 / $0.50"],
            ]
    s.append(table(rows, [1.25, 2.6, 1.9, 1.25]))
    s.append(P("* Anthropic list prices, December 2026. Amazon Bedrock bills Claude at its own rates, which can differ "
               "slightly; check the Bedrock pricing page before we commit. Web search costs $10 per 1,000 searches.", "small"))
    s.append(P("Alternatives considered", "h2"))
    s.append(bullets([
        "<b>OpenAI GPT on Azure</b> and <b>Google Gemini on Vertex AI</b> are capable, but they would put your data in a second "
        "cloud alongside AWS. Keeping everything in AWS means one security boundary and one bill.",
        "<b>Open-weight models (Llama, Mistral) hosted on your own server:</b> the most private option, but a GPU server "
        "costs $400 to $1,500 or more per month, which is far above the cost of Bedrock at your volume. Writing quality for the "
        "book is also noticeably weaker. Not recommended.",
        "<b>Our approach:</b> the code keeps the model behind one interface, so we can swap models later without rework.",
    ]))

    # ---- Section 6
    s.append(P("6. Risk areas and how each is controlled", "h1"))
    rows = [["Risk", "What could go wrong", "Control", "Residual"],
            ["Hallucination", "A wrong fact in a prospect brief or digest reaches a client",
             "Sources required for each claim; [unverified] tags; a 'no source, no claim' rule in the prompt; you review before use", "Medium"],
            ["Prompt injection", "A malicious email or web page tells the agent to leak data or send mail",
             "Agents <b>cannot send</b>, only draft; outside content is treated as data, not instructions; no tool can email third parties", "Low"],
            ["Unapproved actions", "Something is sent without your OK",
             "Approval gate built into the system: OAuth scopes do not allow sending; SMS goes only to your number", "Low"],
            ["Credential leak", "A token or key is exposed",
             "Secrets Manager, least-privilege scopes, rotation, kill switch, no secrets in code or logs", "Low"],
            ["Privacy of third parties", "Profiling contacts or storing personal data",
             "Only public professional signals; no scraping; you can delete any contact's data", "Low"],
            ["<b>Meeting recording consent</b>", "Recording without consent. <b>Florida requires all-party consent</b>; NJ and NY require one party",
             "Use the platform's built-in recording notice; tell participants; use only transcripts the platform already produces", "Needs your policy"],
            ["Regulatory and records", "Client communications may fall under firm record-keeping rules (for example FINRA or SEC if a broker-dealer or RIA is involved)",
             "Drafts are kept in the audit log; please confirm with compliance which outputs count as business records", "Confirm"],
            ["Manuscript IP and confidentiality", "The book leaks or the voice profile is reused",
             "Isolated T4 store with its own key; no training; export and delete at any time", "Low"],
            ["Over-reliance and tone", "Coaching feedback is wrong or biased", "Scores show their evidence (quotes and timestamps); trends over time matter more than single scores", "Medium"],
            ["Vendor and cost", "Price or model changes", "Model interface can be swapped; monthly budget alarms; per-agent spend caps", "Low"],
            ]
    s.append(table(rows, [1.3, 2.0, 2.9, 0.8]))

    s.append(P("7. How the ground rules are enforced", "h1"))
    rows = [["Ground rule", "How the system enforces it"],
            ["Drafts and recommends; you approve", "OAuth scopes allow drafts only. Every outbound item goes through an approval queue in the app or the email draft folder."],
            ["Minimum access, revocable at once", "Read-only or draft scopes, one secret per integration, kill switch, per-agent IAM roles"],
            ["All activity logged", "Append-only audit_log table plus CloudTrail; viewable and exportable"],
            ["Sources and uncertainty flags", "Output format requires citations; validation rejects briefs that have no sources"],
            ["Book and voice private and exportable", "Separate encrypted store; one-click export to DOCX or Markdown; delete on request"],
            ]
    s.append(table(rows, [2.2, 4.8]))
    s.append(Spacer(1, 6))
    s.append(P("Decisions needed from you", "h2"))
    s.append(bullets([
        "Google Workspace or Microsoft 365?  Zoom or Teams?  Which tool holds StradIT delivery data?",
        "Recording-consent wording for SI meetings, and whether compliance must review record-keeping.",
        "Your mobile number for SMS, and the time for the daily digest (for example 6:30 AM ET).",
        "Whether to use your Apollo or ZoomInfo seats for job-change and funding signals.",
    ]))
    build(OUT / "01_Solution_Overview_Data_Security_Models.pdf", "Personal AI - Solution Overview", s)


# =====================================================================================
# PDF 2 - Technical: agents, implementation, timeline, AWS + LLM cost
# =====================================================================================
def pdf2():
    s = []
    s += [P("Personal AI Chief-of-Staff", "title"),
          P("Document 2 of 2 - Technical Design: agents, implementation plan, timeline, low-cost AWS deployment and "
            "monthly cost", "sub"),
          P("Version 1.0 - December 2026 - Draft for review", "small"), Spacer(1, 8)]

    s.append(callout(
        "<b>Summary.</b> <b>1 orchestrator and 6 specialist agents</b>, plus 4 plain (non-AI) services. Built in Python "
        "(FastAPI) on Claude through Amazon Bedrock, with PostgreSQL (database <b>personal_ai</b>, with pgvector) as the "
        "memory. Deployed on <b>one small EC2 instance and a small RDS database</b>. "
        "Estimated run cost is <b>about $45 to $60 per month for AWS</b> and <b>about $50 to $90 per month for the LLM</b> at "
        "normal use, so <b>roughly $100 to $150 per month in total</b>. Phase 1 takes 6 weeks; everything is live in "
        "about 18 to 20 weeks.", GREEN))

    # ---- Agents
    s.append(P("1. How many agents and what each does", "h1"))
    s.append(P("We group the 15 capabilities into 6 specialist agents by the data and skills they share. That avoids 15 "
               "separate agents to maintain, and each agent's permissions stay small."))
    rows = [["#", "Agent", "Capabilities", "Default model", "Tools / data it can touch"],
            ["0", "Orchestrator (router)", "Reads your request (SMS, email or app), routes it to an agent and enforces the approval gate",
             "Haiku 5.5", "Agent registry, approval queue"],
            ["1", "Briefing Agent", "Market and tech digest; StradIT weekly report; weather and local activities (sunrise and sunset)",
             "Haiku 5.5 to filter, then Sonnet 5.5 to write", "Web search, RSS, weather API, events API, read-only Jira/DevOps"],
            ["2", "Prospect Intel Agent", "Prospect brief in about 90 seconds (priorities, news, pain points, offer, hook)",
             "Sonnet 5.5 (parallel searches)", "Web search and fetch, Apollo/ZoomInfo (optional), offer catalog"],
            ["3", "Relationship Agent", "Relationship radar (90+ days, trigger events), personal note drafts, occasion memory and SMS",
             "Haiku 5.5 for triggers, Sonnet 5.5 for drafts", "contacts, interactions, occasions tables; email metadata; draft-only mail"],
            ["4", "Meeting Intelligence Agent", "SI aggregator, rating and improvements, talk-time and tone coach, objection library, weekly stop-doing list",
             "Opus 5.5 for coaching, Sonnet 5.5 for library and lists", "Transcripts, meetings, insights, objections tables"],
            ["5", "Thinking Tools Agent", "30-second generator, contrarian lens, regret minimizer",
             "Sonnet 5.5 for the 30-second tool; Opus 5.5 for contrarian and regret", "File upload (deck, email), curated sources"],
            ["6", "Ghostwriter Agent", "Voice profile, interviews, outline, theme and consistency tracking, chapter drafts and revisions",
             "Opus 5.5 (1M context, prompt caching)", "Isolated book schema and bucket (T4) only"],
            ]
    s.append(table(rows, [0.25, 1.25, 2.45, 1.35, 1.7]))
    s.append(P("Non-AI services (deterministic code)", "h2"))
    s.append(bullets([
        "<b>Scheduler:</b> Amazon EventBridge Scheduler triggers the daily, weekly and Friday-to-Sunday jobs (free at this volume).",
        "<b>Approval and delivery gateway:</b> the only component allowed to send. It saves email drafts and sends SMS to you only.",
        "<b>Ingestion:</b> pulls Zoom or Teams transcripts, contacts and RSS feeds, and computes talk-time per speaker in code "
        "(not by the LLM, so the numbers are exact).",
        "<b>Audit and cost meter:</b> logs each call, its token use and its cost per agent, and enforces monthly caps.",
    ]))

    # ---- Architecture
    s.append(P("2. Architecture", "h1"))
    arch = [["Layer", "Component", "Notes"],
            ["Channels", "Email (Amazon SES and Gmail/Outlook drafts), SMS (AWS End User Messaging or Twilio), PWA web app",
             "Inbound SMS and email become requests to the orchestrator"],
            ["API and app", "FastAPI (Python 3.12) and a small React or HTMX front end, served behind Caddy with HTTPS",
             "Sign-in with Amazon Cognito and MFA"],
            ["Agent runtime", "Claude Messages API on Bedrock (Anthropic Python SDK, AnthropicBedrockMantle client); tool use; prompt caching",
             "Each agent is a Python module with its own tools and IAM role"],
            ["Jobs", "EventBridge Scheduler, then SQS, then a worker process", "Retries; a dead-letter queue for failed jobs"],
            ["Memory", "PostgreSQL 16 (database <b>personal_ai</b>) with the <b>pgvector</b> extension for semantic recall",
             "Contacts, meetings, objections and the book's themes are searchable by meaning"],
            ["Files", "S3: transcripts, uploads, the book (separate bucket), exports", "SSE-KMS; versioning on the book bucket"],
            ["Security", "Secrets Manager, KMS, IAM, CloudTrail, CloudWatch alarms, AWS Budgets", "Kill switch = Lambda or CLI"],
            ]
    s.append(table(arch, [1.1, 3.6, 2.3]))
    s.append(Spacer(1, 4))
    s.append(P("<b>Request flow (example - prospect brief):</b> you text 'Brief: Acme Wealth' -&gt; the SMS webhook passes it "
               "to the Orchestrator, which routes it to the Prospect Intel Agent -&gt; the agent runs 6 to 10 parallel web "
               "searches and an optional Apollo lookup -&gt; Sonnet 5.5 writes a 1-page brief with citations -&gt; code "
               "checks the format (length, sources present) -&gt; the brief is stored, logged and delivered to the app "
               "and by email. Target: under 90 seconds.", "p"))

    s.append(P("3. Database design (personal_ai)", "h1"))
    rows = [["Schema", "Main tables"],
            ["core", "users, settings, integrations (token references only), agent_runs, audit_log (append-only), cost_ledger"],
            ["brief", "topics, watchlist, companies, news_items (with embeddings), digests, prospect_briefs"],
            ["people", "contacts, interactions, trigger_events, occasions, preferences, drafts"],
            ["meet", "meetings, transcripts, speaker_stats (talk-time), advice_log, contribution_scores, objections, responses, stop_doing"],
            ["think", "requests, pitches, contrarian_reviews, regret_briefs"],
            ["book (T4, separate role)", "voice_profile, outline, chapters, chapter_versions, interviews, themes, consistency_notes"],
            ["ops", "approvals, deliveries, schedules"],
            ]
    s.append(table(rows, [1.6, 5.4]))
    s.append(P("The local database <b>personal_ai</b> has been created on postgresql://localhost:5432 for development. "
               "In AWS the same schema runs on RDS. Migrations are managed with Alembic.", "small"))

    # ---- Timeline
    s.append(PageBreak())
    s.append(P("4. Implementation plan and timeline", "h1"))
    s.append(P("Assumes 1 senior engineer full-time and about 2 hours a week of your time for feedback (more during book interviews)."))
    rows = [["Weeks", "Phase", "Deliverables", "Exit criteria"],
            ["1", "Foundation", "AWS account setup, IAM, VPC, RDS, S3, KMS, Secrets Manager; DB schema; audit log; approval queue; SES; SMS 10DLC registration started; Cognito sign-in",
             "Hello-world agent runs end to end with logging"],
            ["2", "P1 - Market digest", "Topic and watchlist setup; news ingestion; Haiku filter, then Sonnet digest; sources required; daily and weekly schedule",
             "5 consecutive digests rated useful by you"],
            ["3", "P1 - Prospect brief and 30-second tool", "Parallel search; 1-page template; offer mapping; hook line; 30-second pitch from upload or paste",
             "10 test companies under 90 seconds; you accept 8 of 10"],
            ["4-5", "P1 - SI meeting aggregator", "Zoom or Teams transcript ingestion; talk-time computed in code; contribution rating; tone and brevity coach; advice log",
             "Scorecards for 5 real meetings, with evidence quotes"],
            ["6", "P1 - Hardening", "Evaluation set, cost caps, alarms, kill switch, user acceptance testing, runbook", "<b>Phase 1 live</b>"],
            ["7-10", "Phase 2", "Weather and local; StradIT weekly report; relationship radar and drafts; occasion memory over SMS; contrarian lens",
             "Each feature passes acceptance with you"],
            ["11-14", "Phase 3", "Objection library; weekly stop-doing list; regret minimizer; app polish, search and export",
             "All 15 capabilities live"],
            ["4-20 (parallel)", "Book ghostwriter", "Voice profile from chapters 1 and 2 (week 4); outline and theme map (week 5); weekly interviews; about 1 chapter every 2 weeks, revised and approved by you",
             "Pace depends on your interviews and approvals"],
            ]
    s.append(table(rows, [0.75, 1.3, 3.25, 1.7], row_colors={5: GREEN}))
    s.append(P("Realistic total: <b>Phase 1 in 6 weeks</b>; all features in <b>about 14 weeks</b>; the book runs alongside, "
               "and a 10-chapter book usually needs 4 to 6 months of interviews.", "small"))

    s.append(P("Engineering practices", "h2"))
    s.append(bullets([
        "Infrastructure as code (Terraform or AWS CDK), so the whole environment can be rebuilt or torn down.",
        "Evaluation suite per agent (sample inputs and graded outputs), run before every change to prompts or models.",
        "Prompt caching on large, stable context (voice profile, manuscript, playbooks), which cuts repeat input cost by up to 90%.",
        "Structured outputs (JSON schemas) for briefs and scorecards, so they always have the same shape and length.",
        "Least-privilege IAM role per agent; secrets are never written to logs; daily RDS backups kept 7 days.",
    ]))

    # ---- AWS cost
    s.append(P("5. Low-cost AWS deployment and monthly cost", "h1"))
    s.append(P("<b>Recommended: 'Lean' setup.</b> One ARM (Graviton) EC2 instance runs the API, worker and scheduler "
               "consumer in Docker. A managed RDS PostgreSQL instance holds the data, which gives backups and encryption "
               "without extra work. The instance sits in a public subnet with a strict security group, and RDS sits in a "
               "private subnet, so we <b>avoid the NAT Gateway (about $33 per month)</b>. Region: us-east-1."))
    rows = [["Service", "Size / usage", "Est. $ / month"],
            ["EC2 (app and worker)", "t4g.small, 2 vCPU, 2 GB, on-demand (a 1-year Savings Plan cuts this about 35%)", "$12-13"],
            ["EBS for EC2", "20 GB gp3", "$1.60"],
            ["Public IPv4 address", "1 Elastic IP", "$3.60"],
            ["RDS PostgreSQL", "db.t4g.micro, Single-AZ, 20 GB gp3, 7-day backups", "$14-16"],
            ["S3", "Under 10 GB plus requests", "$0.50"],
            ["KMS", "2 customer-managed keys (general and book)", "$2"],
            ["Secrets Manager", "About 8 secrets", "$3.20"],
            ["CloudWatch logs and alarms", "About 5 GB of logs, 10 alarms", "$3-5"],
            ["Cognito, EventBridge, SQS, Lambda", "Single user, low volume", "About $0 (free tiers)"],
            ["SES email", "About 300 emails", "$0.10"],
            ["SMS (End User Messaging or Twilio)", "About 200 messages plus 10DLC campaign fee", "$5-12"],
            ["Route 53 (custom domain)", "1 hosted zone", "$0.50"],
            ["<b>AWS subtotal</b>", "", "<b>About $45-60</b>"],
            ["Optional: Amazon Transcribe", "Only if Zoom or Teams transcripts are not available; 20 hours at $0.024 per minute", "+$29"],
            ["Optional: higher availability", "RDS Multi-AZ, ECS Fargate, ALB", "+$60-90"],
            ]
    s.append(table(rows, [2.0, 3.7, 1.3], row_colors={13: GREEN}))
    s.append(P("Prices are approximate us-east-1 on-demand rates; confirm with the AWS Pricing Calculator. "
               "Cheaper option: run PostgreSQL in Docker on the same EC2 instance (saves about $15 per month, but you "
               "manage backups yourself). Not recommended for the book and transcripts.", "small"))

    # ---- LLM cost
    s.append(P("6. LLM cost estimate (Claude)", "h1"))
    s.append(P("Usage assumptions for one executive. List prices per 1M tokens (input / output): Opus 5.5 $4 / $20, "
               "Sonnet 5.5 $2 / $10, Haiku 5.5 $0.10 / $0.50. Web search $10 per 1,000. Reading from the prompt cache "
               "costs about 10% of normal input."))
    rows = [["Workload", "Volume / month", "Model", "Tokens per run (in / out)", "Est. $ / month"],
            ["Market and tech digest", "30 daily (or 4 weekly)", "Haiku, then Sonnet", "60K / 2K, plus 15 searches", "$9"],
            ["StradIT weekly report", "4", "Sonnet", "50K / 3K", "$0.50"],
            ["Weather and local (Fri to Sun events)", "30 + 12", "Haiku / Sonnet", "10K / 1K; 20K / 1K", "$1"],
            ["Prospect intel briefs", "20", "Sonnet", "80K / 2K, plus 10 searches", "$6"],
            ["Relationship radar and drafts", "30 scans + 4 batches of drafts", "Haiku / Sonnet", "50K / 1K; 100K / 5K", "$2"],
            ["Occasion messages", "About 10", "Sonnet", "3K / 0.3K", "$0.10"],
            ["SI meeting aggregator and coach", "20 meetings", "Opus", "25K / 3K", "$3.50"],
            ["Objection library and stop-doing", "8 weekly runs", "Sonnet", "60K / 3K", "$1.20"],
            ["30-second, contrarian and regret", "About 50", "Sonnet / Opus", "15-20K / 1-2K", "$3"],
            ["Book ghostwriter", "About 2 chapters, with interviews and revisions", "Opus (cached)", "150K cached / 8K per draft pass", "$15-25"],
            ["Thinking-token buffer (about 30%)", "", "", "", "$12-15"],
            ["<b>LLM subtotal (typical)</b>", "", "", "", "<b>About $50-65</b>"],
            ]
    s.append(table(rows, [1.85, 1.35, 1.05, 1.7, 1.05], row_colors={12: GREEN}))
    s.append(Spacer(1, 4))
    rows = [["Scenario", "LLM", "AWS", "Total / month"],
            ["Light (weekly digest, few briefs, book paused)", "$20-30", "$45", "<b>About $65-75</b>"],
            ["<b>Typical (as above)</b>", "$50-65", "$50", "<b>About $100-115</b>"],
            ["Heavy (daily everything, 40 briefs, 40 meetings, active book)", "$120-160", "$60-90", "<b>About $180-250</b>"],
            ]
    s.append(table(rows, [3.4, 1.1, 1.1, 1.4], row_colors={2: GREEN}))
    s.append(P("Not included: one-time build effort; third-party subscriptions you may already have (Apollo, ZoomInfo, "
               "Zoom or Teams). Bedrock rates for Claude can differ slightly from Anthropic list prices. "
               "AWS Budgets alerts at 80% and 100% of a monthly cap you set (suggested: $200).", "small"))

    s.append(P("7. Cost controls built in", "h1"))
    s.append(bullets([
        "Model routing: Haiku does the high-volume sorting; Opus only where its quality matters (book, coaching).",
        "Prompt caching for the voice profile, manuscript and playbooks; the Batch API (50% off) for overnight jobs such as "
        "the weekly library and stop-doing runs.",
        "A monthly spending cap per agent, enforced from the cost ledger; when a cap is reached, the agent pauses and you get an alert.",
        "Graviton (ARM) instance; no NAT Gateway; single-AZ database; a Savings Plan once usage is stable.",
    ]))

    s.append(P("8. Next steps", "h1"))
    s.append(bullets([
        "Confirm the decisions in Document 1, section 7 (email and meeting platforms, StradIT data source, consent policy).",
        "Create or choose the AWS account; enable Claude model access in Amazon Bedrock (us-east-1).",
        "Start SMS 10DLC registration (lead time 1 to 3 weeks).",
        "Week 1 kickoff: foundation build against the <b>personal_ai</b> schema.",
    ]))
    build(OUT / "02_Technical_Architecture_Timeline_AWS_Cost.pdf", "Personal AI - Technical Design", s)


if __name__ == "__main__":
    pdf1()
    pdf2()

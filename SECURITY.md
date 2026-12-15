# Security

## Reporting a vulnerability

Report it privately through GitHub: open the repository's **Security** tab and choose
**Report a vulnerability** (a private security advisory). Do not open a public issue.
Use fictional CVs and fictional contact data in reports.

## Trust boundaries

- **CVs go to the LLM provider you configure.** cv-blinder removes contact details and
  the surname first, but the rest of the CV text (first name, employers, roles,
  education) is sent to the provider you set in `LLM_PROVIDER` and `LLM_BASE_URL`.
  Choose a provider and a data agreement that suit that content.
- **API keys come from environment variables.** The tool never writes a key to disk.
  Do not put one in a file in the repo.
- **The PII gate is a safety net, not a guarantee.** It checks the finished PDF against
  the values the scrubber removed and against common contact patterns. A value the
  scrubber never saw, such as a name written in an unusual way, can pass. Read the PDF
  before it is shared.
- **Output files contain personal data.** The `.blind.json`, `.html`, `.qa.md` and PDF
  files, and the ref code registry, can identify a person. Keep them outside the repo
  and apply your own retention rules.
- **Input documents are untrusted.** The tool parses PDF, DOCX, TXT and Markdown files
  with third-party libraries, and it prints HTML with headless Chrome. Candidate text is
  HTML-escaped before printing.

"""Generate the sample PDF documents in the NovaTech knowledge base.

The knowledge base includes a few PDFs for format diversity. Their text is authored here
so the binaries are reproducible and reviewable; regenerate with:

    python scripts/build_pdf_kb.py

PDF *parsing* into the index is a later slice (ticket T4); these files are committed now so
that work has realistic inputs. Requires the dev dependency ``fpdf2``.
"""

from __future__ import annotations

from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos

Section = tuple[str, list[str]]


def _block(pdf: FPDF, text: str, size: int, style: str = "") -> None:
    pdf.set_font("Helvetica", style, size)
    # Return the cursor to the left margin on the next line; otherwise fpdf2 leaves x at
    # the right edge and the following block has no horizontal space to render into.
    pdf.multi_cell(0, 7, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def _render(path: Path, title: str, sections: list[Section]) -> None:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    _block(pdf, title, 16, "B")
    pdf.ln(2)
    for heading, paragraphs in sections:
        _block(pdf, heading, 12, "B")
        for para in paragraphs:
            _block(pdf, para, 11)
        pdf.ln(2)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    print(f"wrote {path}")


def main() -> None:
    _render(
        Path("kb/hr/code-of-conduct.pdf"),
        "NovaTech Solutions - Code of Conduct",
        [
            ("Our values", [
                "NovaTech employees act with integrity, respect, and accountability. This "
                "Code applies to every employee, contractor, and vendor acting on NovaTech's "
                "behalf.",
            ]),
            ("Anti-harassment", [
                "NovaTech has zero tolerance for harassment or discrimination of any kind. "
                "Concerns can be raised confidentially with HR or through the ethics line, "
                "and retaliation against anyone who reports in good faith is itself a "
                "violation.",
            ]),
            ("Conflicts of interest", [
                "Disclose any personal, financial, or family interest that could influence "
                "your work at NovaTech to your manager before it becomes an issue.",
            ]),
        ],
    )
    _render(
        Path("kb/it/data-security-policy.pdf"),
        "NovaTech Solutions - Data Security Policy",
        [
            ("Data classification", [
                "NovaTech data is classified as Public, Internal, Confidential, or "
                "Restricted. Confidential and Restricted data must never be stored on "
                "personal devices or shared outside approved systems.",
            ]),
            ("Acceptable use", [
                "Company devices are for business use and must run full-disk encryption and "
                "an active screen lock. Report a lost or stolen device to the IT Service Desk "
                "immediately so it can be wiped remotely.",
            ]),
            ("Incident reporting", [
                "Report suspected phishing, malware, or data loss as a Critical IT ticket "
                "without delay, even if you are unsure it is real.",
            ]),
        ],
    )
    _render(
        Path("kb/onboarding/welcome-handbook.pdf"),
        "Welcome to NovaTech - New Joiner Handbook",
        [
            ("Your first week", [
                "This handbook summarises what to expect in your first week. Your onboarding "
                "buddy and manager will walk you through each item.",
            ]),
            ("Key contacts", [
                "IT setup and access: IT Service Desk, extension 2020.",
                "Benefits and leave: the HR portal, or people@novatech.example.",
                "Payroll and tax: the Payroll portal, or payroll@novatech.example.",
            ]),
        ],
    )


if __name__ == "__main__":
    main()

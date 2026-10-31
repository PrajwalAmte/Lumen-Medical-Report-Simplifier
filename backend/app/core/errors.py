"""
Patient-facing failure messages.

Everything a patient may read about a failed analysis lives here, so wording
stays consistent and can be reviewed (or translated) in one place.
"""


class UserFacingError(Exception):
    """A problem the patient can act on (bad scan, locked PDF, …).

    ``str(exc)`` is shown in the UI as-is, so keep it plain-language and free
    of internals.  Any other exception that fails a job is logged in full and
    shown to the patient as GENERIC_FAILURE.
    """


GENERIC_FAILURE = (
    "Something went wrong while analysing your report. Please try again in a "
    "few minutes. If it keeps failing, try uploading a PDF instead of a photo "
    "(or the other way round)."
)

TIMEOUT = (
    "Analysing this document took too long. Large or very detailed files can "
    "do this — try uploading only the pages with your test results."
)

RETRY_EXHAUSTED = (
    "We tried to analyse this document more than once but couldn't finish. "
    "Please upload it again; if the problem continues, try a different file."
)

NO_TEXT_FOUND = (
    "We couldn't read any text in this file. If it's a photo, make sure the "
    "page is flat, well-lit and in focus, then try again. Uploading the "
    "original PDF from your lab usually works best."
)

PDF_PASSWORD_PROTECTED = (
    "This PDF is password-protected. Please open it, save or print it as a new "
    "PDF without a password, and upload that copy."
)

PDF_DAMAGED = (
    "This PDF appears to be damaged and couldn't be opened. Try downloading it "
    "again from your lab, or upload a photo of the report instead."
)

IMAGE_UNREADABLE = (
    "This image couldn't be opened. Please upload a JPG or PNG photo, or the "
    "PDF report from your lab."
)


def too_many_pages(page_count: int, limit: int) -> str:
    return (
        f"This PDF has {page_count} pages; we can analyse up to {limit} at a time. "
        f"Please upload only the pages with your test results or prescription."
    )

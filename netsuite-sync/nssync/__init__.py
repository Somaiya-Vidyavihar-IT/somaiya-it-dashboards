"""NetSuite Sync status job: reads Salesforce (SELECT only) and fills the private status Sheet."""


class JobError(Exception):
    """A failed run. `code` is a short fixed word: safe to log and to show on the page."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code

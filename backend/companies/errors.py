class CompanyError(Exception):
    def __init__(self, code, status):
        self.code = code
        self.status = status
        super().__init__(code)

"""Independent outcome verification for local software, data, and filesystem changes."""

from .checks import Checker, CheckContext, CheckOutcome, CheckStatus
from .common import VerifyAnythingError
from .contract import Contract
from .engine import CheckResult, Result, Verdict, VerificationSession, verify
from .evidence import EvidenceStore
from .version import __version__

__all__ = [
    "Checker", "CheckContext", "CheckOutcome", "CheckResult", "CheckStatus", "Contract",
    "EvidenceStore", "Result", "Verdict", "VerificationSession", "VerifyAnythingError",
    "__version__", "verify",
]

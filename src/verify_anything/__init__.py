"""Independent outcome verification for local software, data, and filesystem changes."""

from .checks import Checker, CheckContext, CheckOutcome, CheckStatus
from .common import VerifyAnythingError
from .contract import Contract
from .engine import CheckResult, Result, Verdict, VerificationSession, verify, verify_candidate
from .evidence import EvidenceStore
from .portable import PortableReplay, export_portable_evidence, replay_portable_evidence
from .runner import DockerCandidate
from .signing import EvidenceAttestation, attest_evidence, replay_attested_evidence, verify_attestation
from .version import __version__

__all__ = [
    "Checker", "CheckContext", "CheckOutcome", "CheckResult", "CheckStatus", "Contract", "DockerCandidate",
    "EvidenceAttestation", "EvidenceStore", "PortableReplay", "Result", "Verdict", "VerificationSession",
    "VerifyAnythingError", "__version__", "attest_evidence", "export_portable_evidence",
    "replay_attested_evidence", "replay_portable_evidence", "verify", "verify_attestation", "verify_candidate",
]

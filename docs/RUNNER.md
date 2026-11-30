# Docker candidate verification

Use the opt-in runner to verify the final directory tree produced by one expressly authorized local operation. Supply a preloaded candidate image ID, a separately trusted and preloaded observer image ID, an absolute Docker client and local Unix socket, explicit argv, and a verifier-owned initial folder. The observer image provides trusted `/bin/sleep`, `/bin/cat`, and `/usr/bin/find` executables. The operator can supply the same image for both roles when the image also meets the observer trust requirements.

Set `CANDIDATE_IMAGE_ID` and `OBSERVER_IMAGE_ID` to the preloaded IDs and `DOCKER_CLIENT` to the absolute Docker binary path. From the checkout, run the software fixture and retain its evidence:

```sh
verify-anything run examples/software/contract.json \
    --before examples/software/before --image "$CANDIDATE_IMAGE_ID" \
    --observer-image "$OBSERVER_IMAGE_ID" --docker "$DOCKER_CLIENT" \
    --socket /var/run/docker.sock --exec /bin/sh --arg=-c \
    --arg='printf "{\"feature_enabled\":true,\"protocol\":2}\n" > /out/settings.json' \
    --evidence-dir .verify-anything/candidate-example
```

The Python SDK takes the same execution inputs.

```python
from pathlib import Path

from verify_anything import Contract, DockerCandidate, verify_candidate

candidate = DockerCandidate(
    image=candidate_image_id,
    observer_image=trusted_observer_image_id,
    docker=Path("/usr/bin/docker"),
    socket=Path("/var/run/docker.sock"),
    argv=("/bin/sh", "-c", 'cat /before/input.txt > /out/result.txt'),
    timeout_seconds=15,
    scratch_bytes=8_388_608,
)
result = verify_candidate(
    Contract.load("contract.json"),
    before=Path("settled-input"),
    candidate=candidate,
)
print(result.to_dict())
```

An image ID takes the form `sha256:<64 lowercase hexadecimal digits>`. The Docker daemon must recognize both IDs locally. Use a Linux daemon with seccomp, CPU quotas, PID limits, and memory and swap limits. Provision input permissions that UID 65534 can read, and keep credentials out of the input and both images. [Docker resource constraints](https://docs.docker.com/engine/containers/resource_constraints/)

## State and evidence

The verifier captures the settled initial tree before it contacts Docker. It stages those bytes and file modes privately, and binds them at `/before` read-only. The candidate runs as UID and GID 65534 with working directory `/out`. Its scratch filesystem starts empty. Write the full final tree to `/out`, including any paths that should persist unchanged from the initial tree. The contract compares the initial and final snapshots, so omitting an initial path represents removal.

The runner sets a read-only root, drops all capabilities, disables privilege escalation, uses a private network-free namespace and discards candidate output streams. Image environment values are blanked, and the runner supplies a fixed PATH, HOME and TMPDIR. Each container has a 0.5 CPU quota, 128 MiB memory budget, 32-process limit and restricted file descriptors. The candidate scratch volume uses tmpfs with a 1–32 MiB size limit, a 4,096-inode limit, and no device files, setuid execution, or direct executable files from the scratch mount. [Docker tmpfs behavior](https://docs.docker.com/engine/storage/tmpfs/)

The trusted observer holds a read-only mount after the candidate exits. The verifier checks that this holder is running and observes the same read-only tmpfs before execution and on both sides of output collection. It uses fixed `find` commands to enumerate paths, regular files, and directories through bounded NUL-delimited streams. The snapshot comes from a separate bounded Docker tar stream, and its paths and types must match the inventory exactly. Regular files and directories, including empty directories and file modes, populate the final snapshot. An unsupported node, missing entry, archive or inventory error, or exceeded limit yields an inconclusive result. [Docker archive transfer](https://docs.docker.com/reference/cli/docker/container/cp/)

The candidate exit status and final snapshot play separate roles. A completed zero exit allows the contract checks to evaluate the observed tree. Candidate timeout, nonzero exit, output capture errors and unconfirmed cleanup yield an inconclusive outcome. The receipt includes both image IDs and SHA-256 digests of argv and the runner configuration.

## Local boundaries

Keep Docker client and daemon access with the verifier operator. The daemon and the trusted observer image are part of the verification boundary. The execution deadline begins when the verifier starts the candidate. Setup, output collection and cleanup have separate deadlines. The running verifier requests cleanup on each outcome and interruption. Crash recovery for an abruptly killed verifier belongs to the operator. Its candidate, holder and volume share a unique `verify-anything.runner` label. Host kernel and runtime security, multi-tenant execution, and independent isolation qualification remain separate release work.

Run the optional integration checks with a preloaded benign Alpine image and an explicitly selected local Docker socket:

```sh
export VERIFY_ANYTHING_RUNNER_IMAGE='sha256:REPLACE_WITH_LOCAL_IMAGE_ID'
export VERIFY_ANYTHING_RUNNER_OBSERVER_IMAGE="$VERIFY_ANYTHING_RUNNER_IMAGE"
export VERIFY_ANYTHING_DOCKER=/usr/bin/docker
export VERIFY_ANYTHING_DOCKER_SOCKET=/var/run/docker.sock
python -m unittest discover -s tests -p test_runner.py -v
```

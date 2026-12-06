"""Run local chart contracts against explicit synthetic inputs, using stdlib only."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def main() -> None:
    helm, output_arg = sys.argv[1:]
    output = Path(output_arg)
    output.mkdir(parents=True, exist_ok=True)
    proof = Path(__file__).resolve().parent
    results: list[dict[str, object]] = []

    def run(
        name: str,
        chart: str,
        values: dict[str, object] | None,
        *,
        success: bool,
        reason: str = "",
        lint: bool = False,
    ) -> None:
        args = [helm, "lint", "--strict"] if lint else [helm, "template", "mock-only"]
        args.append(str(proof / "charts" / chart))
        if values is not None:
            fixture = output / f"{name}.values.json"
            fixture.write_text(json.dumps(values, indent=2) + "\n")
            args.extend(["-f", str(fixture)])
        completed = subprocess.run(args, capture_output=True, text=True, check=False)
        log = completed.stdout + completed.stderr
        (output / f"{name}.log").write_text(log)
        passed = (completed.returncode == 0) == success and (success or reason in log)
        results.append(
            {
                "case": name,
                "passed": passed,
                "expected_success": success,
                "exit_code": completed.returncode,
                "expected_diagnostic": reason,
            }
        )
        (output / "helm-results.json").write_text(json.dumps(results, indent=2) + "\n")
        if not passed:
            raise SystemExit(
                f"Helm contract failed: {name}; see {output / (name + '.log')}"
            )
        if success and not lint:
            (output / f"{chart}.mock.rendered.yaml").write_text(completed.stdout)

    fixtures: dict[str, dict[str, object]] = {
        chart: json.loads((proof / "fixtures" / f"{chart}.mock.json").read_text())
        for chart in ("bootstrap", "health")
    }
    for chart, values in fixtures.items():
        run(f"{chart}-lint", chart, values, success=True, lint=True)
        run(f"{chart}-render", chart, values, success=True)
        run(f"{chart}-missing-values", chart, None, success=False, reason="image")
        common_cases: list[tuple[str, dict[str, object], str]] = [
            (
                "mutable-image",
                {
                    "image": (
                        "111122223333.dkr.ecr.ap-southeast-1.amazonaws.com/proof:latest"
                    )
                },
                "image",
            ),
            (
                "public-network",
                {"operatorPrivateCidrs": ["0.0.0.0/0"]},
                "operatorPrivateCidrs",
            ),
            (
                "malformed-private-network",
                {"operatorPrivateCidrs": ["10.999.0.0/24"]},
                "operatorPrivateCidrs",
            ),
            (
                "oversized-private-network",
                {"operatorPrivateCidrs": ["10.0.0.0/8"]},
                "operatorPrivateCidrs",
            ),
            (
                "wrong-region-image",
                {"image": str(values["image"]).replace("ap-southeast-1", "us-east-1")},
                "image",
            ),
        ]
        for name, change, reason in common_cases:
            run(
                f"{chart}-{name}",
                chart,
                {**values, **change},
                success=False,
                reason=reason,
            )

    base = fixtures["bootstrap"]
    bootstrap_cases: list[tuple[str, dict[str, object], str]] = [
        ("mutable-commit", {"repositoryCommit": "main"}, "repositoryCommit"),
        ("missing-repository", {"repositoryUrl": ""}, "repositoryUrl"),
        (
            "untrusted-repository-url",
            {"repositoryUrl": "https://github.com.example.invalid/a/b"},
            "repositoryUrl",
        ),
        (
            "one-subnet",
            {"privateSubnetIds": ["subnet-0123456789abcdef0"]},
            "privateSubnetIds",
        ),
        (
            "duplicate-subnets",
            {"privateSubnetIds": ["subnet-0123456789abcdef0"] * 2},
            "privateSubnetIds",
        ),
        (
            "cross-account-image",
            {"image": str(base["image"]).replace("111122223333", "444455556666")},
            "image must belong",
        ),
        (
            "cross-account-certificate",
            {
                "certificateArn": str(base["certificateArn"]).replace(
                    "111122223333", "444455556666"
                )
            },
            "certificateArn must match",
        ),
        (
            "cross-region-certificate",
            {
                "certificateArn": str(base["certificateArn"]).replace(
                    "ap-southeast-1", "us-east-1"
                )
            },
            "certificateArn",
        ),
        (
            "cross-account-cluster",
            {
                "clusterArn": str(base["clusterArn"]).replace(
                    "111122223333", "444455556666"
                )
            },
            "clusterArn must match",
        ),
        (
            "other-proof-cluster",
            {
                "clusterArn": str(base["clusterArn"]).replace(
                    "proof-mock", "proof-other"
                )
            },
            "clusterArn must identify",
        ),
        (
            "other-capability-role",
            {
                "argocdCapabilityRoleArn": str(base["argocdCapabilityRoleArn"]).replace(
                    "proof-mock", "proof-other"
                )
            },
            "argocdCapabilityRoleArn must identify",
        ),
        (
            "other-node-role",
            {"nodeRoleName": "opspilot-proof-other-node"},
            "nodeRoleName must identify",
        ),
    ]
    for name, change, reason in bootstrap_cases:
        run(
            f"bootstrap-{name}",
            "bootstrap",
            {**base, **change},
            success=False,
            reason=reason,
        )
    print(
        f"Helm local contracts passed: {len(results)} cases (synthetic fixtures only)."
    )


if __name__ == "__main__":
    main()

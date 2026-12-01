"""Calculate what a fixed first-use cohort could establish under independent sampling."""

import argparse
from fractions import Fraction
import sys

from .run import binomial_cdf, binomial_diagnostic, canonical, cdf_root


TARGET = Fraction(95, 100)
ALPHA = Fraction(5, 100)


def _minimum_attempts(unsuccessful, target, alpha):
    """Find the first sample size whose lower bound meets the target for this failure count."""
    low, high = unsuccessful, unsuccessful + 1
    failure_rate = float(1 - target)
    while binomial_cdf(unsuccessful, high, failure_rate) > float(alpha):
        low, high = high, high * 2
    while high - low > 1:
        middle = (low + high) // 2
        if binomial_cdf(unsuccessful, middle, failure_rate) <= float(alpha):
            high = middle
        else:
            low = middle
    return high


def assess(attempts, unsuccessful):
    if (type(attempts) is not int or not 1 <= attempts <= 1_000
            or type(unsuccessful) is not int or not 0 <= unsuccessful <= attempts):
        raise ValueError("require 1 to 1000 attempts and an unsuccessful count between zero and attempts")
    successes = attempts - unsuccessful
    lower = 1.0 - cdf_root(unsuccessful, attempts, float(ALPHA)) if successes else 0.0
    return {
        "schema_version": 1, "scope": "Hypothetical per-OS onboarding design under independent sampling",
        "attempts": attempts, "on_time_unassisted_successes": successes, "unsuccessful": unsuccessful,
        "observed_target_rate": float(TARGET), "hypothetical_success_rate": successes / attempts,
        "hypothetical_rate_meets_target": Fraction(successes, attempts) >= TARGET,
        "two_sided_exact_95_if_independent": binomial_diagnostic(successes, attempts)["two_sided_95"],
        "one_sided_exact_lower_95_if_independent": lower,
        "minimum_attempts_at_fixed_unsuccessful_count_for_lower_bound": _minimum_attempts(unsuccessful, TARGET, ALPHA),
        "independent_onboarding_measured": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempts", type=int, required=True)
    parser.add_argument("--unsuccessful", type=int, required=True)
    args = parser.parse_args()
    try:
        sys.stdout.buffer.write(canonical(assess(args.attempts, args.unsuccessful)))
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

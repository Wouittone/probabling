# Product scope

The current implementation is an EV-only research planner. The first
mobile release targets individual drivers on iOS and Android. A professional
profile changes the default value of time. Car displays and OEM integrations
are possible later extensions.

## Release requirements

- Return alternatives within **2 seconds at p95** on a typical urban network.
- Use opt-in crowdsourcing. Aggregate on the device, minimize data, upload
  only anonymized aggregates and support deletion. Specify how deletion works
  across local data, uploaded contributions and derived products before launch.
- Restrict settings and trade-off exploration to parked use. During driving,
  show glanceable instructions and alerts. Express risk using text or other
  accessible cues in addition to color.
- Respect legal speed limits. Flag stale data, cold starts and low coverage.
- Provide reproducible open-source builds and public issue tracking.

Paid traffic feeds, OEM contracts, fleet optimization, public transit,
autonomous driving, in-app traffic generation, charger booking and payments
are outside this release.

## Suggested delivery order

1. On-device aggregation and probabilistic edge estimates.
2. Generalized-cost routing with adjustable value of time.
3. Deadline and risk constraints.
4. Pareto alternatives and explanations.
5. Speed-dependent energy models and EV charging plans.
6. Leg reachability and missed-stop recovery.
7. Privacy verification, release and reproducibility.

Apply privacy requirements from the first collection step. Use synthetic
fixtures until the data collection and deletion design has been reviewed.

## Open decisions

- The repository contains an [MIT license](../LICENSE). Confirm the intended
  project license before release.
- Choose the anonymization and aggregation standard, GDPR lawful basis and
  any contribution incentives.
- Define cold-start priors, minimum coverage and data freshness thresholds.
- Validate the personal and professional values of time with users.
- Set default flexible deviation limits and select energy-versus-speed data.
- Assess charging availability data quality and how to represent stale or
  missing station reports.

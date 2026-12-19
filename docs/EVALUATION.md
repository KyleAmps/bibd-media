# Evaluation

## Baseline

The project is at bootstrap stage. Current checks cover necessary BIBD
parameter conditions and exact validation of a supplied block list. They do
not yet exercise FFmpeg, media decoding/rendering, comparison scheduling, or
ranking; those tests are milestone requirements, not completed claims.

## Metrics required for end-to-end evaluation

- Design validity: block size, treatment replication, and unordered-pair
  concurrence counts.
- Candidate resolution: `b * |G|`, compared with `R / 3`.
- Directed order: ordered-pair exposure counts and coverage, reported
  independently of BIBD validity.
- Resources: peak RSS, free RAM/disk before rendering, render time, and proxy
  bytes per candidate.
- Judging: comparisons per candidate, completion rate, tie rate, and
  uncertainty in Bradley-Terry scores.
- Ranking: Bradley-Terry primary estimates with bootstrap confidence
  intervals; Elo reported only as a secondary comparison.

## References

Reference categories are recorded in the durable brief. URLs are intentionally
omitted until verified.

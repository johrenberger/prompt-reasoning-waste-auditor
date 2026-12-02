# Shared harness contract
Profiles: exploratory 5×2×2×2=40; expanded 10×2×4×2=160; formal 20×2×4×3=480. Use independent confirmation after adaptive screening. Freeze tasks, models, prompts, evaluator, budget and schedule. Reset workspace and context every run. Randomize paired blocks. Record all attempts and costs; distinguish infrastructure failures from agent failures. External harness must enforce permissions and ceilings.
V0 unchanged; V1 remove generic reasoning cues; V2 remove mandatory alternatives; V3 add bounded execution. Do not combine interventions. Individual attribution requires individual edits.

For issue #3, `scripts/statistical_evidence.py` joins outcomes to the frozen
schedule by run ID and validates that every variant has an outcome in every
paired task, model and repetition block. Supply an independently verified
success flag, a critical-violation flag and the cost of all attempts for each
scheduled run. `observed_metrics` reports totals and rates for the supplied
arm or model stratum. Statistical tests and promotion decisions are pending.

Primary metrics: verified success and total cost divided by verified successes, including failures. Record input, cached input, output, reasoning tokens (if exposed), latency and tool calls; avoid double counting. No successes means undefined cost per success. Task is independent sampling unit; preserve all paired observations in cluster resampling. Require validated one-sided noninferiority and superiority tests, intersection-union joint tests and Holm adjustment across variants. Default margin 5 pp, observed savings 15%, zero critical violations, model-specific degradation no more than 5 pp as screening. Sparse or degenerate evidence blocks promotion. Confirm on unseen tasks. Statistical engine and provider execution are external, not implemented here.

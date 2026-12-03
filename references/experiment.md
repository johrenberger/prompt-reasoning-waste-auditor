# Shared harness contract
Profiles: exploratory 5×2×2×2=40; expanded 10×2×4×2=160; formal 20×2×4×3=480. Use independent confirmation after adaptive screening. Freeze tasks, models, prompts, evaluator, budget and schedule. Reset workspace and context every run. Randomize paired blocks. Record all attempts and costs; distinguish infrastructure failures from agent failures. External harness must enforce permissions and ceilings.
V0 unchanged; V1 remove generic reasoning cues; V2 remove mandatory alternatives; V3 add bounded execution. Do not combine interventions. Individual attribution requires individual edits.

For issue #3, `scripts/statistical_evidence.py` joins outcomes to the frozen
schedule by run ID and validates that every variant has an outcome in every
paired task, model and repetition block. Supply an independently verified
success flag, a critical-violation flag and the cost of all attempts for each
scheduled run. `observed_metrics` reports totals and rates for the supplied
arm or model stratum.

`scripts/statistical_acceptance.py` screens a frozen, balanced plan. Each
independent task contributes one paired success difference and one paired
influence value for the cost-per-success contrast. The one-sided Student t
tests use a five-percentage-point noninferiority margin and a zero cost
superiority margin. The larger p-value is the intersection-union p-value.
Holm adjustment covers all frozen candidates, including candidates that fail
other checks. The screen also requires at least 15% observed savings, at most
five points of degradation in each model, and zero critical violations in the
candidate and baseline arms.

This is an approximate screen for independent, representative tasks. It
requires 20 paired tasks and at least five tasks with a success in each arm
before inference. Undefined cost ratios and zero estimated variance block
acceptance. Evaluator independence and a separate confirmation on unseen tasks
are required for promotion. The screen does not enforce either requirement.
Experimental analysis requires NumPy and SciPy. The local audit CLI has no
dependency on either.

Primary metrics: verified success and total cost divided by verified successes, including failures. Record input, cached input, output, reasoning tokens (if exposed), latency and tool calls; avoid double counting. No successes means undefined cost per success. Task is the independent sampling unit. Preserve all paired observations within each task. Provider execution and evidence provenance are handled outside the statistical screen.

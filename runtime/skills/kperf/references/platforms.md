# Choose probes by symptom

Prefer available project tooling. Compare the same build mode, scenario and data across revisions. Diagnostic traces and release measurements serve different purposes.

| Scope | Start with | Follow the evidence |
|---|---|---|
| Python, Node.js, Go | Wall time, CPU, peak and retained memory, throughput | Use a sampling profile or the runtime profiler for hot paths. Compare allocation and retention after equivalent cycles. Distinguish CPU work from waiting. |
| API, workers, databases | Latency distribution, errors, throughput under fixed concurrency | Trace slow requests, query count, waits and downstream calls. Check representative data sizes for N+1 behavior. |
| Sheets and Apps Script | Calls per operation, cells per batch, elapsed time | Compare growing input sizes, batch reads and writes, cache effects and lock duration. Test stale data and concurrent writers separately. |
| Web | LCP, INP, CLS, transferred bytes, long tasks | Split field and lab evidence. Use the same device, network profile, route and interaction. Do not present a single simulated click as population INP. |
| Apple apps | Launch, hitches, hangs, memory and energy | Match OS, device and thermal state. Use Instruments, Xcode diagnostics or MetricKit evidence as available. Separate device reproduction from simulator observations. |
| Agent harness | Time to first useful action, total task duration, calls, retries, token use, measured cost | Pin task, provider/model, tool versions, budget and fixtures. Compare successful outcomes and failure rates together. Separate replay overhead from live latency. |

Tail metrics require enough raw observations within each run. Retain the estimator, observation count and window in evidence. A median of run-level p95s describes a typical run's p95, never the pooled distribution. If collection is too sparse or inconsistent, withhold the verdict.

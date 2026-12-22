# Live Redis + MongoDB queue demo

Tested PR #165 backend revision: b026109730aae59157c48064dfc27c3159262248.
Successful run: https://github.com/raghul-2403/Tartarus/actions/runs/50970564539
Job log: https://github.com/raghul-2403/Tartarus/actions/runs/50970564539/job/157354647239

The live run used Redis and MongoDB service containers with the PR's API, queue and worker. The job log recorded queued 0%, running 0%, running 33%, running 66%, and done 100%, followed by "LIVE evidence verified".

The harness verified a completed MongoDB submission, analyzer results of ok / error / ok, and a finished RQ job.

The error was intentional: the demo replaces the analyzer registry with three fixtures, one of which raises an error. It seeds the submission through the repository and enqueues it with the PR queue function; it does not exercise the upload POST or a failing production analyzer.

The run summary contains the tartarus-165-live-evidence artifact (14-day retention) with captured API, MongoDB and worker evidence. Demo source: https://github.com/raghul-2403/Tartarus/tree/d848628/tools/queue-demo
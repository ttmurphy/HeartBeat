# 循环清体力区服流程

`CycleStart` is the independent entry for the `循环清体力` task.

The Agent parses the single-line `循环区服列表` input, preserves order, removes
duplicates, and keeps the current index in task-local memory. Every selection
round overrides only `CycleCurrentServerMatches` and `CycleSelectServer`.

The normal in-process switch path is:

1. Select the current server on the title server list. The task can also start
   directly on the already-open server list.
2. Enter the game and run the Cycle-prefixed stamina pipeline.
3. Optionally run the Cycle-prefixed advertising pipeline.
4. Open the home menu, open settings, and switch the saved account back to the
   title server list.
5. Advance to the next configured server.

`AutoStaminaDepleted`, `WatchAdStart`, `LoginStart`, and the other existing task
entry nodes are not changed. Unknown choice questions retain the existing
failure behavior and stop the cycle task with an Agent log.

The current coordinates are based on the 720 x 1280 emulator layout:

- home menu: `[674, 1018]`
- settings: `[515, 828]`
- switch saved account: `[530, 885]`
- title enter button fallback: `[360, 935]`

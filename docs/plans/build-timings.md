# Keep a build's timings on the build

## Done

Records read door and extender timings from the build. Migration `98cd9e9d4982` filled each
door's empty timing columns from its old `door_timing_variants` row and dropped both variant
tables, their triggers and their snapshot keys. Old history snapshots keep the keys; previews
ignore them.

`Candidate.timing_variants` stays. Expandable door branches still declare named timing
variants (`ExpansionTiming.variant`), and records reduce each configuration to its slowest
one. If a fixed build ever needs several measured behaviours, they should arrive as a field
of the spec, as they do for expansions.

Extenders also store optional extension and retraction reset times from submission form
revision 17 onward. Each reset record requires its corresponding measurement.

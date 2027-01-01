# Flying machines from FMDB

[Flying Machine DB](https://github.com/KK-mp4/fmdb) catalogues 256 flying machines. Its author is
fine with us trying a port. Squid becomes a place to submit and rank them, and FMDB's analyzer
keeps measuring them.

A flying machine repeats exactly in a new position, with all its original blocks. Each repeating
movement is a **movement mode**: a displacement, a cycle length, a push limit and a pinhole size.
69 machines have more than one.

## Done

- `_SchematicRun` runs a schematic in Nucleation for any kind of build. Doors read its result.
- `schematic_simulations` keeps one result per attachment, kind and engine.

## Next

1. Ask FMDB to print each engine's results in `fmdb analyze`. The command already runs its five
   engines but reports only the combined answer.
2. Add `BuildKind.FLYING_MACHINE` with a table of movement modes.
3. Add a `flight` kind of simulation. A flying machine never rests, so its run ends when the blocks
   repeat in another place. Start steps also need to update or power a block, not only use a control.
4. Run `fmdb` as a supervised subprocess. It is AGPL-3.0, so keep it a separate program and publish
   its source. It writes helper programs to its temporary directory and runs them from there.
5. Rank movement modes, not machines. Add speed, block count, push limit and pinhole size.
6. Import the catalogue with its `FM-` IDs, credits and sources.

When engines disagree, a reviewer decides. Four of the five come from one author, so a majority
proves little.

## What Nucleation can fly

Nucleation 0.22.0 loads all 256 files. It reproduced the displacement and cycle of 269 of the 377
modes. Of the rest, 65 did not match, 33 failed one quick attempt and 10 have long cycles that
were not tried. 37 of the 65 need explicit start steps, which the trial could only imitate by
placing blocks. Nucleation has no way to send a bare block update.

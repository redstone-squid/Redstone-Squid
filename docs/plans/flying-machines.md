# Flying machines from FMDB

[Flying Machine DB](https://github.com/KK-mp4/fmdb) catalogues 256 flying machines. Its author is
fine with us trying a port. Squid becomes a place to submit and rank them, and FMDB's analyzer
keeps measuring them.

A flying machine repeats exactly in a new position, with all its original blocks. Each repeating
movement is a **movement mode**: a displacement, a cycle length, a push limit and a pinhole size.
70 machines have more than one.

## Done

- `_SchematicRun` runs a schematic in Nucleation for any kind of build. Doors read its result.
- `schematic_simulations` keeps one result per attachment, kind and engine.
- An upload with pistons but no door goes to `fmdb analyze`, and each engine's movement modes are
  stored. `fmdb` is AGPL-3.0, so it stays a separate program. The worker image builds it from
  [our fork](https://github.com/Glinte/fmdb), which prints each engine's results.

About one machine in ten has too many start positions or too long a cycle to measure in the 30
seconds we allow. An upload also cannot say how to start the machine, which 3 of 32 sampled machines
needed. Both stay unmeasured.

- `BuildKind.FLYING_MACHINE` keeps its movements in `flying_machine_modes`. Engine results prefill the
  submission form but never change a saved build. Speed adds the blocks moved along each axis, as FMDB
  does, and diagonal machines will rank separately. An edit keeps the row of an unchanged movement, so
  that a record can point at it.
- A flying machine must have a schematic, even if only reviewers see it. Its blocks decide three tags:
  Slimeless (no slime or honey), Push-only (no sticky pistons) and No Entities. Every save, new
  schematic and reanalysis corrects them. Blocks that are mid-move hide what they are, so there the
  person's choice stands. Piston counts and push limits stay filters.

## Next

1. Let a submitter give start steps: use a control, or update or power a block at some tick.
2. Fly machines in Nucleation too. A flying machine never rests, so its run ends when the blocks
   repeat in another place.
3. Rank movement modes, not machines. Add speed, block count, push limit and pinhole size. The records page
   calls No Slime Blocks "Slimeless", so give the two different names where both kinds are listed.
4. Import the catalogue with its credits, sources and FMDB's own measurements. Put each `FM-` ID in
   `build_catalogue_entries`, as `2005` for FM-2005, so that the build links back to its page there.
5. Offer the fork's change to FMDB, then build from upstream.

When engines disagree, a reviewer decides. Four of the five come from one author, so a majority
proves little.

## What Nucleation can fly

Nucleation 0.22.0 loads all 256 files. It reproduced the displacement and cycle of 269 of the 377
modes. Of the rest, 65 did not match, 33 failed one quick attempt and 10 have long cycles that
were not tried. 37 of the 65 need explicit start steps, which the trial could only imitate by
placing blocks. Nucleation has no way to send a bare block update.

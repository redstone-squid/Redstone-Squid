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
seconds we allow, and stays unmeasured.

- `build_schematics.launches` keeps how a person says to start the machine, because positions only fit
  one file. A launch is a list of steps that update or power a block at some tick. The engines then
  try only those. Each engine's result names the launch behind every movement, so what an engine found
  never replaces what a person wrote. Files in a draft have launches too.

- `BuildKind.FLYING_MACHINE` keeps its movements in `flying_machine_modes`. Engine results prefill the
  submission form but never change a saved build. Speed adds the blocks moved along each axis, as FMDB
  does. An edit keeps the row of an unchanged movement.
- [Records](../record-computation.md#flying-machines) rank size and speed in each set of directions.
- A flying machine must have a schematic, even if only reviewers see it. Its blocks decide three tags:
  Slimeless (no slime or honey), Push-only (no sticky pistons) and No Entities. Every save, new
  schematic and reanalysis corrects them. Blocks that are mid-move hide what they are, so there the
  person's choice stands. Piston counts and push limits stay filters.

## Next

1. Measure a build again by itself when an edit changes its launches. The edit drops the old flight
   results, and only `python -m squid.worker.reanalyze` measures new ones. Show reviewers the proposed
   launches too: a submission lists no file changes. Picking blocks in the 3D view would beat typing positions.
2. Fly machines in Nucleation too. A flying machine never rests, so its run ends when the blocks
   repeat in another place.
3. The records page calls No Slime Blocks "Slimeless", so give the two different names where both kinds
   are listed.
4. Done on 2027-01-01: FMDB's 256 machines are imported. `scripts/import_fmdb.py` adds new ones when run
   again, and gives the 67 that need start steps their launches.
5. Offer the fork's changes to FMDB, then build from upstream.

When engines disagree, a reviewer decides. Four of the five come from one author, so a majority
proves little.

## What Nucleation can fly

Nucleation 0.22.0 loads all 256 files. It reproduced the displacement and cycle of 269 of the 377
modes. Of the rest, 65 did not match, 33 failed one quick attempt and 10 have long cycles that
were not tried. 37 of the 65 need explicit start steps, which the trial could only imitate by
placing blocks. Nucleation has no way to send a bare block update.

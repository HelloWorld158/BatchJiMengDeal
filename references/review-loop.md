# Stage, measure, retry

## Staging a batch

The user supplies two separate sets, and they go into two separate pools: 引用图 (the images that already show the effect) into `images_As/`, 背景图 (the frames to modify) into `images_Bs/`. Keeping them apart is not housekeeping - a scene file mistaken for a reference teaches the model the wrong thing, and a reference left in the scene pool gets composited onto itself.

Keep three layers so nothing is ever lost:

```text
images_As/     the whole 引用图 pool, never emptied
images_Bs/     the whole 背景图 pool, never emptied
images_A/      the one sample currently in play
images_B/      the current batch of scenes, plus their <stem>.txt prompts
images_B/_prev/ every scene already used, with its prompt kept beside it
accepted/<group>/  the keepers, one folder per attempt group
```

Copy out of the pools; never move or delete them. `scripts/next_group.py` does this: it archives the current `images_B` into `images_B/_prev`, copies the next N unused scenes by name order, and optionally swaps in a named sample. It prints how many scenes remain, which is the number to report when the user asks how much work is left.

### Groups, ratio N and count M

One group is one reference plus N scenes. `N` is the ratio; `M` is how many groups run consecutively.

```bash
python next_group.py 12 --ref <file in images_As>   # default group: 1 reference : 12 scenes
python next_group.py 5  --ref <file in images_As>   # user asked for 1 : 5
```

Defaults when the user is silent: **N = 10, M = 1**. A bare "just run it" means one group, then report and stop. Only chain further groups when the user gave a count, and finish each group completely - stage, generate, review, archive - before staging the next, since `images_A` and `images_B` are shared with the running job.

For M groups, walk `images_As` in name order, taking the next reference each time, and take the next unused N scenes each time. Report after each group how many scenes remain in `images_Bs` and how many references remain, so the user can see how much runway is left.

For several references inside one group, place them all in `images_A` and let the default `pair` mode split the staged scenes evenly by index.

Track usage by filename against `_prev` plus the current batch, not by a counter. A counter drifts the moment a run is interrupted.

### Name order

Both pools are consumed sorted by filename, ascending, and a group is "the next reference plus the next N scenes". `next_group.py`, `montage_dir.py`, `osd_strip.py` and `review_round.py` all work in sorted order, so the same pools always produce the same grouping.

Do not reorder a pool, skip ahead, or pick a favourite file mid-run. If the user wants a different sequence, they rename the files; tell them that is the way to do it. When reporting a group, name the reference and list the scenes by their sorted key so the user can find them.

## Measuring a round

`scripts/review_round.py <output_dir> <tag>` prints one line per scene:

```text
slug         drift=6.43% lower=2.93% box=366x299 w/W=0.143 at(1468,709)
```

- **drift** - share of all pixels that changed. This is the background-preservation score. Low drift with a small box is the target.
- **lower** - share of changed pixels in the bottom 60% of the frame. High values mean the model rebuilt the floor or foreground furniture.
- **box** - width and height of the largest changed blob in the lower region, which is normally the injected object plus its effect.
- **w/W** - box width over frame width. The quickest way to compare "how big is the effect" across a batch.
- **at** - box centre, which tells you whether the object landed in the background or in the camera's face.

It also writes two montages: a fixed-window close-up grid, where object sizes are directly comparable, and a full-frame grid for judging the scene.

Numbers rank a batch. They do not decide it. Always open the montages before accepting, because drift cannot see a relit room, a swapped label, or an effect that reads as fog.

## Deciding keep or re-run

Any feedback the user has already given is the first filter, and it beats everything below. Their comment defines what "good" means for the rest of the job; the numeric thresholds only rank the frames they have not commented on.

Reject a frame when any of these hold:

- The effect is visibly larger than the user asked for, or reads as a plume, column, cloud or room-wide haze.
- The object sits in the foreground when depth was requested.
- Recognisable furniture, equipment rows, vehicles, people or signage moved, multiplied, merged or disappeared.
- The lighting changed: a dark room brightened, a blown-out region given detail, a black-and-white frame tinted.
- The overlay label or timestamp changed, other than being covered by the platform's own badge.
- No result image at all.

Copy keepers into `accepted/<group>/` as soon as they are identified. Do not wait for the group to finish.

## Retrying

Re-run only the rejects, in one call, into a new `--save-dir`:

```powershell
python jimeng_swap.py --new-chat --save-dir "<abs>\output_gNNb" --profile "<abs>\profile" `
  --prompt "<short fallback>" --only "slugA,slugB,slugC"
```

Rewrite the prompt before retrying. Re-sending the same text and expecting a different answer wastes a quarter of an hour. Change the lever that failed:

- Effect too big → add or shrink the relative anchor, tighten the shape bound.
- Object too close → strengthen depth language and name the far end of the frame.
- Scene rebuilt → name the specific objects and their counts, add the copy-not-redraw clause.
- Lighting changed → add the light lock for that frame.
- Whole batch wrong in the same direction → change the sample image, then rewrite.

**Stopping condition.** The attempt limit is a user-facing knob, not a rule of the tool. Default to three attempts per scene, and use whatever count the user asks for instead. A higher limit is worth paying for on a frame the user specifically needs; a lower one is sensible when time or quota is the binding constraint. Either way, rewrite the prompt between attempts - resending identical text and hoping for a different result only spends the budget.

When the limit is reached, record the scene as unusable and name it in the report with the reason, so the user can decide whether to raise the limit, drop the frame, or supply a different scene. Frames with no honest floor, or with repeated furniture the model always rearranges, generally do not yield.

## Screening the reference set

Judge references across groups, not within one group. One bad group usually means bad scenes or bad prompts; the same complaint repeated under one reference means the reference itself is the problem, because its shape carries into every frame it touches.

Keep a small per-reference tally as you go:

```text
reference            first-attempt accepts   typical drift   typical w/W   recurring defect
<name from images_As>   9 / 10                  1-8%           0.03-0.08   none
<name from images_As>   3 / 10                  15-45%         0.2-0.5     effect too tall, no source object
```

Raise a reference with the user once two or three groups show the same defect. Say what you observed, which scenes it hurt, and what you recommend: drop it from the rotation, or replace it with a reference whose effect is smaller, clearly contained by a visible source object, and not blended into haze.

Recommend filtering; do not perform it unilaterally. If the user agrees, leave the file in `images_As` and simply stop selecting it - the pool stays intact and the decision is reversible.

A reference that is hard to generate with is worth stating even when the batch is otherwise fine. It changes what the remaining groups will cost and how many usable frames the user can expect from the pool.

## Preserving attempts

Keep every attempt directory (`output_gNN`, `output_gNNb`, `output_gNN_p2`, ...) and the accepted copies. The user's rule is usually "keep the good output from each try", and a later comparison between attempts is how the prompt method improves.

### Repeat passes of the same group

When the user asks for the same group again, they are asking for more variants of the same reference-and-scene pairing, not a replacement of what already exists.

```bash
# pass 1 already produced output_gNN and accepted/gNN/
python jimeng_swap.py --new-chat --save-dir "<abs>\output_gNN_p2" --profile "<abs>\profile" `
  --prompt "<short fallback>"
```

- Leave `images_A`, `images_B` and their `.txt` prompts untouched between passes so the passes are directly comparable. Rewrite a prompt only when the user asked for a change.
- One directory per pass. Reusing the previous `--save-dir` wipes that pass's results, because the save directory is cleared at start unless `--keep-output`.
- Accepted keepers accumulate under one naming rule - either `<scene stem>__p2.png` or `accepted/<group>/p2/`. Without a pass marker the second copy of the same scene has an identical filename and replaces the first.
- A keeper from pass 1 is still a keeper in pass 2. Never delete it because a later pass produced something you prefer, and never prune duplicates unless the user asks.
- Verify the accepted count for the group grew after each pass. A decrease means something was overwritten or lost; restore from the pass directories before moving on.

Verify accepted counts at the end of each group. Accepted folders can lose files silently; if a count is short, re-copy from the attempt directories for that group before continuing.

## Reporting a group

Give the user: the group id, the reference used and its position in the name order, the scenes consumed in sorted order, how many passes of that group have run, accepted count versus attempted count for each pass, the montages worth opening, any scene dropped with the reason, and any reference that is starting to look hard to generate. Keep the numbers from `review_round.py` in the notes but lead with what the images actually look like.

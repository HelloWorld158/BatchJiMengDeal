# Writing the prompt

Every prompt in this workflow controls two independent things:

1. **The injected effect** - what it is, how big, where it sits, how it behaves.
2. **The scene** - everything that must survive the edit.

Most bad results are failures of the second control, not the first. Write both explicitly.

## Skeleton

Use the same slot order for every image in a batch, and fill each slot with that image's own content. The shared order is what makes results comparable between rounds; the differing bodies are what stop the model from collapsing the batch into one generic answer.

```text
EFFECT   what the effect looks like, copied from the sample image
TARGET   the object that produces it, in singular, with material and state
PLACEMENT where it sits, expressed as a depth ("far end", "behind X", "against the back wall")
ANCHOR   its size relative to one named object already in the scene
SHAPE    how far it develops, and what forms it must not take
SCENE    the objects that must not move, resize, vanish or be occluded
LIGHT    lighting/exposure facts that must not change
OSD      the camera label text and timestamp, quoted verbatim
CAMERA   camera, angle, exposure, "no new text"
```

Keep the wording different per image even when the structure repeats. Two identical prompts in one batch is a bug.

## Filling the slots from the actual image

Look at the frame first (`scripts/montage_dir.py`), then read its overlay text (`scripts/osd_strip.py`). Write from what you see.

- **TARGET**: name one object, not a class. "ONE shallow round stainless steel basin" beats "a container". Add its state ("with smouldering pale ash") because that constrains the effect better than describing the effect alone.
- **PLACEMENT**: give depth, not coordinates. The model understands "at the far end of the aisle where the two rows converge" and ignores "x=1400, y=900". If the frame has a strong perspective line, use it.
- **ANCHOR**: pick a small, unmistakable object already in the frame and state the comparison. Valve handwheel, railing post base, cabinet foot, one barrel, one floor tile, one shelf tray, the manhole cover, a chair. This is the single most effective lever for shrinking an oversized effect.
- **SCENE**: name three to six concrete objects and their count. "Both rows keep their exact number, width, height, spacing and doors" is worth writing whenever the frame contains repeated furniture. Add "do not clear space for the basin" if the frame looks cluttered.
- **LIGHT**: state the fragile lighting fact of that specific frame. An overexposed panel must stay blown out. A dark corner must not be lifted. A backlit silhouette keeps its intensity. A black-and-white frame stays black-and-white at the same contrast.
- **OSD**: quote the label and timestamp exactly as printed, including the date format the camera uses. Some frames carry no readable overlay; then write "the existing timestamp" instead of inventing one.

## Fold the user's feedback into the slots

When the user reacts to a trial batch, translate the comment into the slot that controls it, then apply it to every later prompt in the job. Their stated preference outranks the defaults and the numeric thresholds.

| What the user says | Which slot changes |
|---|---|
| too big, too tall, too wide | SHAPE - tighten the rise and spread bounds |
| too close, in the foreground | PLACEMENT - force depth, name the far end of the frame |
| the room changed, furniture moved | SCENE - name more objects and their counts, add the copy-not-redraw clause |
| the lighting changed, room got brighter | LIGHT - lock the specific bright or dark region |
| the colour looks wrong | EFFECT - name the tint, or forbid it |
| keep this reference, keep this scene | not a prompt change - a pool decision, respect it |

If a piece of feedback seems likely to cost acceptance rate or extra attempts, say so in one line and still write the prompt the way the user asked. Do not silently keep the old wording because it measured better.

## Tuning by effect category

Change the EFFECT, TARGET and SHAPE slots to the category the sample belongs to. Do not reuse smoke wording for fire, or vice versa.

- **Smoke**: describe a trace, not a volume. Words that work: faint, thin, translucent, barely clearing the rim, dissolving within one object diameter. Words that backfire: "smoke rising", "column of smoke", "billowing".
- **Fire**: describe the flame envelope and its containment. Name the vessel it lives inside, keep the flame height relative to that vessel, and forbid spread beyond it. Add "no glow on surrounding surfaces" if the model starts lighting the room.
- **Steam or vapour**: keep it attached to a source and short-lived; state that it does not fill the room and does not read as fog.
- **Dust**: describe a small falling or settling plume near the ground, and forbid a suspended cloud.
- **Liquid leak or spray**: describe the source point, the fall path, and forbid pooling where the original frame has none.

For any category, the same three dials apply: how far the effect develops, how wide it spreads, and whether it tints the surrounding air.

## Tuning by scene type

Recognise the frame's failure mode and pre-empt it in the SCENE and PLACEMENT slots.

- **Wide open floor or yard**: the object lands in the foreground. Force depth ("at the far edge near the horizon", "never nearer than the middle distance") and anchor against a distant object.
- **Long aisle, corridor, cabinet rows**: repeated furniture gets shortened, merged or rearranged. Lock the count and the spacing, and place the object at the vanishing point.
- **Cluttered equipment areas**: the model clears space to make room. Say explicitly that nothing may be moved, removed or resized to make room.
- **Dark or infrared frames**: the model brightens the room. State that the darkness must not be lifted and the smoke must not glow.
- **Already hazy frames**: the model amplifies existing haze into a cloud. State that the haze stays exactly as thin as it is and that no fog may be added.
- **Overexposed regions**: the model "fixes" the blown-out area into a detailed wall. Describe the region as blank and featureless and require it to stay blank.
- **Close-up machinery with no visible floor**: there is nowhere honest to put the object. Either place it on the smallest real ledge, or treat the frame as unusable rather than forcing it.
- **Frames with people**: lock the person's position, pose and clothing, and keep the object away from them.

## Levers, strongest first

1. **The sample image.** Its own shape dominates. A sample with a tall plume yields tall plumes regardless of wording. If a whole batch is wrong in the same direction, change the sample before rewriting prompts.
2. **The relative size anchor.**
3. **Depth language** in PLACEMENT.
4. **Named-object scene locks.**
5. **Numeric fractions** of frame width and height. Useful as a secondary bound; weak on their own.
6. **Prohibition lists** ("no plume, no cloud, no haze"). Cheap to add, mildly effective.

## Length discipline

Write the shared slots as constants in the generator script and the per-image body inline, then assert the limit:

```python
for slug, text in sorted(P.items()):
    print(slug, len(text))
assert all(len(t) <= LIMIT for t in P.values())
```

When a prompt is over budget, trim in this order: shorten the scene description, then the prohibition list, then the numeric fractions. Never cut the anchor or the OSD lock - those are the two slots that actually pay for themselves.

## Anti-patterns

- One prompt reused across a batch.
- Describing only the effect and never the scene.
- Pixel or percentage sizes with no in-frame comparison.
- Adjectives about realism ("photorealistic", "high quality", "8k") instead of constraints.
- Asking for the effect and its environment change at once ("add atmosphere", "make it look like a fire broke out").
- Inventing label text or timestamps that are not on the frame.
- Reusing one prompt across the batch when the effect description came from text.

## Single-image mode (no sample image)

When the job runs with `--mode single` there is no sample image at all, so the first lever in "Levers, strongest first" does not exist. The prompt text carries the whole instruction:

- **EFFECT** is written from the client's description, not copied from a frame. Name what it looks like, its tint and its bounds with the same vocabulary as the category sections above; without a sample to dominate, the text is the only shape reference.
- **TARGET and PLACEMENT** must name an object that already exists in the frame, or describe the effect's source as newly placed with an in-frame anchor. If there is nowhere honest to put the effect, say so and ask instead of forcing it.
- **ANCHOR and the prohibition lists carry the size control** that a sample would otherwise carry. After any client complaint about scale, repeat the anchor in every later prompt.
- SCENE, LIGHT, OSD and CAMERA slots are filled exactly as in pair mode; a single-image frame is still a surveillance copy, not a redraw.
- Per-scene bodies still differ even when every scene shares one effect description; the batch must not collapse into one generic answer.

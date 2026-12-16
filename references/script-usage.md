# `jimeng_swap.py` reference

Playwright-driven batch runner for 即梦 image generation. It reads two folders in the script's own directory, pairs them, and for each pair uploads both images, fills the prompt, submits, waits for the new result, and downloads it.

A working copy ships at [../scripts/jimeng_swap.py](../scripts/jimeng_swap.py). Install it into the target workspace with `scripts/bootstrap.py` rather than asking the user to supply it.

## Dependencies

- Python packages: `playwright`, and for the review helpers `Pillow`, `numpy`, `scipy` - see [../scripts/requirements.txt](../scripts/requirements.txt).
- A Playwright browser channel: `python -m playwright install msedge` or `chromium`.
- A persistent browser profile already signed in to 即梦. This one is the user's own: it stores that person's cookies and login, it is per account and per machine, and it is not something this skill ships or transfers. Create an empty directory and let the user sign in during the first run, or point `--profile` at one they already have.

## Where the script looks for files

`images_A`, `images_B` and the default `output` resolve against `SCRIPT_DIR`, the directory containing `jimeng_swap.py` itself. Running the copy from the skill folder therefore reads the wrong folders. Keep one copy per workspace.

## Folder contract

```text
<script dir>/
|-- images_A/    the reference(s) currently in play - each carries the effect to inject
|-- images_B/    the scene batch currently in play - the frames to modify
|-- images_B/<scene stem>.txt   optional per-image prompt, overrides --prompt
```

The pools behind them hold the user's two supplied sets: `images_As/` for 引用图, `images_Bs/` for 背景图. `next_group.py` copies from the pools into `images_A` and `images_B`.

Only image extensions count (`.jpg .jpeg .png .webp .bmp`). Both folders are read in sorted filename order.

## Pairing

- `--mode pair`: one round per index, `max(len(A), len(B))` rounds total, wrapping both lists independently. With one file in `images_A` and twelve in `images_B`, you get exactly those twelve pairs - the default 1 reference : 12 scenes. With two references and twelve scenes, each reference is used six times.
- `--mode combo`: full cross product, every sample against every scene. Plan the round count before using it.
- `--mode single`: 每轮只输入场景图一张，不传引用图。`images_A` 可以空着。输出名去掉 `A.._` 前缀，CSV 的 `A` 列留空。用在"提示词本身已经说清楚要什么"的场合。
- `--only a,b,c`: keeps only scenes whose filename contains one of those comma-separated substrings. It filters scenes, never samples.
- `--max N`: cap the number of rounds, useful for a cheap two-round probe before committing to a batch.

The ratio is a user choice. Default to twelve scenes per reference and switch to whatever the user states, such as five.

## Flags

| Flag | Default | What it actually does |
|---|---|---|
| `--url` | `JIMENG_URL` if set, else `https://jimeng.jianying.com/ai-tool/home` | Target page. The account-neutral home page is the default: 即梦 now redirects the old `/ai-tool/generate?workspace=<id>` link, and a baked-in workspace id belongs to whoever created it. Pass `--url` to aim at a specific workspace. |
| `--profile` | `JIMENG_PROFILE` if set, else `profile/` beside the script | Persistent Chromium/Edge user data directory that is already signed in to 即梦. |
| `--browser` | `msedge` | `msedge` or `chromium`, must match an installed channel. |
| `--mode` | `single` | `single` = 每轮只输入场景图一张（默认）; `pair` = 引用图 + 场景图两张; `combo` = 两张全交叉. |
| `--model` | `JIMENG_MODEL` if set, else `Seedream 4.7` | Generation model to select on the page, matched against the option text. Pass an empty string to leave the page's current model alone. |
| `--gen-count` | 1 | The page's 「N张」 control - click it and it opens a row of numbers 1..8. Default forces **1 张 per submission**; `0` leaves whatever the page already has alone. If the control cannot be found the run logs `[张数] …` and continues instead of aborting. |
| `--min-credits` | -1 | Floor on the account's 积分 checked before anything is submitted. `-1` = auto, computed as this instance's round count × `--gen-count`. Any number you give replaces the estimate. |
| `--credit-check` | on | Read the 积分 balance from the top-right of the page and refuse to submit when it is below the floor. `--no-credit-check` turns the gate off. |
| `--repeat` | 1 | Generations per pair. Multiplies round count. |
| `--workers` | 3 | Parallel browser instances, any count you name. Clones the profile per worker (`<profile>_wN`). With no `--prompt` it first opens one window and captures a handwritten prompt once - unless every scene already has its own `<stem>.txt`, in which case the capture is skipped. `--workers 1` is a single serial window. |
| `--group-size` | 12 | Rounds per group, cut from the round list in scene-name order. This is the 每个引用图配几张背景图 knob. `0` means the whole staged batch is one group. Groups are the unit that decides when a new conversation is opened. |
| `--prompt` | empty | Fallback prompt. Empty means the script waits for you to type once in the browser. |
| `--idle` | 10 | Seconds of typing pause that counts as "finished" in manual-prompt mode. |
| `--delay` | 0 | Sleep between rounds. |
| `--chat-limit` | 12 | Only live with `--new-chat always`: submissions per conversation before the script closes it and opens a new one. 0 disables. In the default `boundary` mode it is ignored, because the group boundary is the switch point. It defaults to the same number as `--group-size` so a group is not split in half when you opt into it. |
| `--close-wait` | 30 | Seconds to wait for the last generation before switching conversations. |
| `--max` | 0 | Round cap, 0 means all. |
| `--save-dir` | `<script dir>/output` | Output directory. **Wiped before the run unless `--keep-output`.** |
| `--no-download` | off | Generate only; results stay on the page. |
| `--gen-timeout` | 180 | Seconds to wait for a new result image after submitting. |
| `--save-count` | 1 | How many result images to take per round. |
| `--preview-only` | off | Skip the original download and take the low-resolution preview only. |
| `--keep-output` | off | Do not clear `--save-dir` first. |
| `--new-chat` | `boundary` | Conversation policy, see "Groups and conversations". `boundary` = one fresh conversation per group, none inside a group. `always` = per group plus the `--chat-limit` switches inside it. `never` = no new conversation at all. A bare `--new-chat` means `boundary`. |
| `--only` | empty | Substring filter on scene filenames. |

## Groups and conversations

The script now knows what a group is. `--group-size` cuts the round list into consecutive blocks of that many rounds, in scene-name order, and the conversation policy follows the blocks:

- **Inside a group: no new conversation.** Each instance opens one conversation and keeps it for the whole group. `--chat-limit` does not fire mid-group in the default mode.
- **Between groups: a new conversation.** At the start of every group each instance clicks 创作 and works in that fresh conversation, so the result stream of a group contains only that group's images.
- Groups are **serial between instances only at the boundary**: each instance runs its own share of every group, in group order. Instance A can still be finishing group 1 while instance B starts group 2. There is no barrier, because a barrier would let one stalled instance hold the whole batch hostage.
- One instance, one conversation per group. Instances cannot share a conversation: each one decides what is "new" by diffing the result stream against its own baseline snapshot, so a shared conversation would make every instance download the other instances' images under the wrong filenames.
- `--new-chat never` exists for the case where you deliberately want to keep appending into the conversation already on the page. Then the baseline snapshot is the only thing separating old results from new ones, and a heavy conversation is slower to scan.
- `--new-chat always` restores the old behaviour of switching on `--chat-limit` as well. Use it when a group is much larger than the page can hold comfortably.

The log states the policy before anything is submitted: `计划 … ＝ N 组（每组最多 M 轮）× W 个实例并行` and `对话策略：组间开新对话（每组 1 个），组内不切换`. Each instance prefixes its lines with `[W1]`..`[Wn]` and prints a `########## 组 g/N ##########` banner when there is more than one group.

## Output

- One file per saved result, named `A<nn>_<sample stem>__B<nn>_<scene stem>__r<round>_<index>.png`, or `.webp` when only a preview was available.
- `results.csv` in the same directory with columns `stem, A, B, file, url`. Use it to trace any output back to its pair.

## Running it as a background job

The run is long and interactive with the browser. Start it in a persistent shell session, redirect the log to a file, then wait in long blocks:

```powershell
python jimeng_swap.py --new-chat --save-dir "<abs>\output_gNN" --profile "<abs>\profile" `
  --prompt "<short fallback>" 2>&1 | Tee-Object -FilePath log_gNN.txt
```

For a retry pass, add `--only` and a new `--save-dir`:

```powershell
python jimeng_swap.py --new-chat --save-dir "<abs>\output_gNNb" --profile "<abs>\profile" `
  --prompt "<short fallback>" --only "slugA,slugB" 2>&1 | Tee-Object -FilePath log_gNNb.txt
```

For a full repeat pass of the same group - the user asked for the same reference and the same scenes again - drop `--only` and still use a fresh `--save-dir`:

```powershell
python jimeng_swap.py --new-chat --save-dir "<abs>\output_gNN_p2" --profile "<abs>\profile" `
  --prompt "<short fallback>" 2>&1 | Tee-Object -FilePath log_gNN_p2.txt
```

Never point a repeat pass at the previous pass's directory: `--save-dir` is cleared at start, so doing that erases the first pass. Accepted keepers accumulate separately and a new pass never removes them.

## Known runtime quirks

- **Defaults are 3 instances and 12 rounds per group.** A bare `python jimeng_swap.py` now opens three browser windows, each with its own cloned profile, and treats the staged batch as groups of twelve. Pass `--workers 1` for the old single-window behaviour, `--group-size 0` when the whole staged batch is one group.
- **A group is not a reference.** `--group-size` cuts by round count in scene-name order. With several references staged in `pair` mode, the references interleave across a group exactly as they always did; grouping changes when conversations are opened, not how pairs are formed.
- **图片生成 is enforced, and the run refuses to continue without it.** `ensure_creation_type()` forces the creation type to 图片生成 - Agent 模式 and every other type are rejected - and it runs after the page is ready, after `--new-chat` opens a fresh conversation, after `--chat-limit` switches to a new one, and again as a per-round check before each submit, because a new conversation resets the page to its defaults. If the type cannot be confirmed the worker logs `[中止] 创作类型不是「图片生成」…` and stops without submitting anything, so a wrong-mode run never produces frames.
- **The model is the user's choice.** `--model` names the option to select, defaulting to `Seedream 4.7` or `JIMENG_MODEL`. Match the label as the page spells it. `--model ""` skips the switch and keeps whatever the page already has. Watch `[模型] 目标 = … ，当前 = …` to confirm the switch landed; `未找到模型选择器` means the page layout changed and the run continued on the page's own model.
- Read `[类型] 创作类型 = 图片生成` in the startup log before judging any result. It is the first thing to check when a batch looks like it was generated in the wrong mode.
- **Upload race.** The second image can be swallowed while the first is still a blob. The script waits for the thumbnail and the blob-to-link transition; if a round logs an upload failure it skipped that pair rather than producing a bad image.
- **生成张数 is a page setting, not a download setting.** `--gen-count` decides how many images 即梦 produces; `--save-count` only decides how many of them get downloaded. Leaving `--gen-count 0` while the page sits on 4张 means four generations per submission and four times the credit. Check `[张数] 已是 1 张` or `[张数] 目标 = 1 张，当前 = 1张` in the startup log.
- **积分 gate.** Each instance reads the balance from the header (`credit-amount-text`) and the unit price from the 「1/张」 chip in the input bar before submitting anything, and logs `[积分] 余额 = 11，本实例 4 轮 × 1 张，页面单价 1/张，门槛 4`. When the balance is below the floor it logs `[积分不足] 余额 X 低于所需 Y，本实例不提交任何生成` and closes that instance without spending a credit. The check is per instance, so with `--workers 3` each instance budgets only its own share. If the balance cannot be read the run warns and continues - a page redesign must not be able to silently stop production.
- **Clipboard fallback inserts an `@filename` chip** into the editor, which the script then clears. A leftover chip changes the prompt, so check the log line reporting remaining reference thumbnails.
- **A round can return nothing.** 即梦 occasionally produces no result image and the log says so. Retry once; if it fails twice, record the scene as unusable rather than looping.
- **Missing download button** forces a fallback to the 480x270 preview `.webp`. That file is too small to judge detail; re-run it rather than reviewing it.
- **An "AI generated" badge** is stamped by 即梦 in a corner and can overlap the camera overlay. That is not background drift.
- **Two runs on one profile** deadlock the browser. Serialise them, or use `--workers`, which clones the profile.

## Small-target helpers (crop_stage.py / paste_back.py)

When the object to modify is small in the frame, the loop becomes crop → generate → paste back. The judgment rule and workflow live in the 「Small targets」 section of SKILL.md; this is the file-level contract.

### Draft box list (input to crop_stage.py)

A JSON array, one entry per scene:

```json
[
  {"tag": "g24_01", "scene": "1_20261214_112800_50", "box": [790, 215, 950, 275]},
  {"tag": "g24_02", "scene": "2_20261214_112800_103", "box": [0.08, 0.73, 0.24, 0.97], "force": true}
]
```

- `tag`: the crop's filename stem, unique inside the group; it becomes the staged scene name and the key paste_back.py searches results by.
- `scene`: source frame stem inside `images_Bs/` (extension optional).
- `box`: `[x0, y0, x1, y1]`, pixels or 0-1 fractions (auto-detected: every value ≤ 1.0 → fractions).
- `force` / `skip`: wording-rule override - crop whatever the ratio / never crop. Any other keys (night, prompt, ...) ride through into the manifest.

### crop_stage.py

```bash
python crop_stage.py --group g24 --boxes _boxes_g24.json \
  [--threshold 0.10] [--scale 4] [--src-dir images_Bs] [--dest images_Bs] \
  [--sheet _crops/g24_boxes.png] [--dry] [--stage]
```

Classifies every entry (box area < `--threshold` of the frame area, or `force`), crops the small targets, upscales them LANCZOS, writes `<tag>.png` into `--dest` and the authoritative `_manifest_<group>.json`. `--dry` plus `--sheet` verifies boxes visually before anything is written; the sheet draws each box in red with its ratio and classification. `--stage` also copies the group's crops into `images_B` (previous batch archived to `images_B/_prev`) - the recommended route for generation, because the full frames share `images_Bs` and `next_group.py`'s name order would stage those first. The manifest is never overwritten by accident: an existing `_manifest_<group>.json` aborts the run. Exits 1 on any ERROR entry (missing frame, bad box, duplicate tag).

### _manifest_<group>.json (output of crop_stage.py, input to paste_back.py)

One entry per cropped scene: `tag`, `scene`, `box` (pixel ints), `scale`, `ratio` (box area / frame area), `src` (source frame path), `reason`, plus every extra key from the draft. paste_back.py reads only this file to map results back onto frames - never re-derive the mapping from filenames.

### paste_back.py

```bash
python paste_back.py g24 [--outdir output_g24] [--dest composite_g24] \
  [--badge 0.17,0.10 | none] [--feather 2] [--margin 3] [--scale 3] \
  [--aspect-tol 0.2] [--no-sheet]
```

Finds each `<tag>` result in the outdir, accepting the runner's name shapes (`tag.png.png` from the download-button path, `tag.png` / `tag.jpg`, then any file containing the tag), applies the aspect-ratio guard, the AI-badge corner mask and edge feathering, and composites onto the frame recorded in `src`. Writes `composite_g24/<scene>.png` (new files only - source frames are never touched), zoomed review crops `_crops/g24_<tag>_comp.png`, and 2x2 before/after sheets `_crops/g24_qc<N>.png`. A result whose aspect differs from the box by more than `--aspect-tol` is platform artwork, not the edited crop: reported BAD-ASPECT and never pasted. Exits 1 when any entry is MISS, BAD-ASPECT or unreadable.

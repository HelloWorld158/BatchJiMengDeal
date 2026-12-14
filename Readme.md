# jimeng-swap

用即梦 (Jimeng) 批量生图的技能：把「效果」注入大量监控/场景图，支持双图模式（引用图+背景图）和单图模式（背景图+提示词）。

## 安装

1. 把本文件夹放到技能目录：`~/.codex/skills/jimeng-swap`（Codex 会自动加载技能）。
2. 安装依赖（Python 3 + 以下包 + 浏览器通道）：

```bash
pip install -r requirements.txt
python -m playwright install msedge   # 或 chromium，与 --browser 保持一致
```

3. 为每个任务初始化工作区（建目录结构 + 空 profile）：

```bash
python scripts/bootstrap.py <工作区目录>
```

## 登录（profile）

- 首次运行会打开浏览器；未登录时请在窗口里扫码/短信登录，脚本会一直等到登录完成。
- 登录态自动保存在 `<工作区>/profile`（项目文件夹内）。每次运行都显式传 `--profile <工作区>/profile` 优先使用这个本地 profile，绝不指向系统浏览器目录。会话过期需重扫一次。
- profile 是个人登录态：永不提交进 git，永不拷贝给别人或别的机器。

## 使用方法

两种模式：

- 单图模式（默认 `--mode single`）：只送背景图，效果完全靠提示词描述，`images_A` 可为空。
- 双图模式 `--mode pair`：引用图（自带效果，如烟雾/火/蒸汽）+ 背景图，逐张配对。

标准流程（以单图模式为例，双图模式多暂存一步引用图，其余相同）：

1. 预检：

```bash
python scripts/preflight_single.py <工作区>   # 单图模式
python scripts/preflight.py <工作区>          # 双图模式
```

2. 把背景图放进 `images_Bs/`（双图模式再把引用图放进 `images_As/`），然后暂存一组（默认 12 张一组）：

```bash
python scripts/next_group_single.py 12                          # 单图模式
python scripts/next_group.py 12 --ref <引用图文件名>            # 双图模式
```

3. 逐张观察画面，为每张图写一条提示词，存成与图同名的 `images_B/<场景文件名>.txt`。写法见 `references/prompt-writing.md`。
4. 生成（在 `<工作区>` 目录里运行）：

```bash
python jimeng_swap.py --mode single --workers 1 --group-size 12 \
  --save-dir output_g01 --profile "<工作区>/profile" --model ""
```

模式默认就是 single，上面命令里的 `--mode single` 可省略；双图模式要显式传 `--mode pair`。默认值：每组 12 张、每次提交 1 张（`--gen-count 1`）、被拒场景最多重试 3 次、默认 3 个并行实例（`--workers 3`，测试时用 `--workers 1`）。
5. 复核与验收：用 `scripts/review_round.py`、`scripts/montage_dir.py`、`scripts/osd_strip.py` 看结果；客户保留的图复制进 `accepted/<组>/`；要改的图基于原提示词修改后用 `--only <文件名>` 重跑到新的 `--save-dir`。accepted 只增不删。

## 目录结构

```text
<工作区>/
|-- images_As/   引用图池（双图模式）
|-- images_Bs/   背景图池
|-- images_A/    当前在用的引用图（单图模式可为空）
|-- images_B/    当前在用的背景图 + 同名 .txt 提示词
|-- accepted/    验收保留的结果
|-- output*/     每次运行的结果目录（重跑换新目录）
|-- profile/     浏览器登录态（勿提交、勿外传）
|-- jimeng_swap.py 等脚本
```

## 注意

- 生成类型锁定「图片生成」，其它模式会被拒绝。
- 不混放两个池子，不删除、不重命名用户的源文件夹。
- 完整流程、分组/对话策略、提示词写法、复核循环见 `SKILL.md` 与 `references/`。

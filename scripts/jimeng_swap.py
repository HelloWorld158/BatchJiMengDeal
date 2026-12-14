# -*- coding: utf-8 -*-
"""
即梦「A 样本 + B 场景」双图批量生成器（重写版，骨架源自 jimeng_autogen.py）
==========================================================================
流程：
  1. 打开页面，创作类型强制切到「图片生成」（不接受 Agent 模式），模型用 --model 指定，默认 Seedream 4.7
  2. 启动后等待你在浏览器输入框手动写一次提示词（停手 idle 秒自动确认），之后每轮复用
  3. 每轮：清空输入 → 上传 images_A / images_B 各一张 → 回填提示词 → 点生成
  4. 确认提交后自动删除输入内容，等本轮结果图进入结果流并下载落盘
     （--no-download 则只生成不下载，结果留在页面上）

上传通道（实测结论）：
  · 2026 新版即梦：点「上传参考」调 File System Access API 的原生文件框，
    Playwright 接管不了该系统对话框，点完无反应 —— 旧通道因此失效。
  · 新主通道：直接向输入区参考位派发 dragenter/dragover/drop（DataTransfer 携带
    File 字节），一步完成上传+绑定参考图，全程不需要任何对话框。逐张 drop 并确认
    参考位计数递增。发送前仍等 blob 转 CDN 链，防止漏参考图。
  · 兜底顺序保留：点上传槽接 file chooser（set_input_files）→ 剪贴板 Ctrl+V
    （此方式页面会往输入框插一个 @文件名 内联块，脚本随即清掉）

用法：
  python jimeng_swap.py                     # 全部图对，各生成 1 次
  python jimeng_swap.py --repeat 2          # 每对生成 2 次
  python jimeng_swap.py --max 2             # 只跑前 2 轮（验证用）
  python jimeng_swap.py --prompt "固定提示词"  # 跳过手写等待
  python jimeng_swap.py --delay 0           # 轮间不等，最快速度（默认）
  python jimeng_swap.py --workers 3 --prompt "固定提示词"
                                            # 多开 3 个窗口并行生成（自动克隆 profile，默认 3）
  python jimeng_swap.py --workers 1         # 单窗口串行
  python jimeng_swap.py --group-size 5      # 每 5 轮算一组：组内不切换对话，组间各开一个新对话
  python jimeng_swap.py --new-chat never    # 全程不新开对话，沿用页面当前对话
  python jimeng_swap.py --new-chat always --chat-limit 10
                                            # 组内也切换：单对话累计提交后开新对话（默认 12）
  python jimeng_swap.py --gen-timeout 240    # 提交后等结果图落盘的最长秒数（默认 180）
  python jimeng_swap.py --gen-count 1        # 每次只生成 1 张（默认 1；0=不碰页面当前张数）
  python jimeng_swap.py --mode single        # 默认：每轮只输入场景图一张，不传引用图
  python jimeng_swap.py --no-download        # 只发送不下载

输出：
  ./output/A01_xxx__B01_yyy__r1_1.webp       每轮下载的结果图
  ./output/results.csv                       每张结果对应哪组 A/B、第几轮
  每次开跑前默认清空 ./output（--keep-output 可保留旧结果）
"""

import argparse
import concurrent.futures
import csv
import base64
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
import os

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_URL = os.environ.get(
    "JIMENG_URL", "https://jimeng.jianying.com/ai-tool/home")
DEFAULT_PROFILE = os.environ.get("JIMENG_PROFILE", str(SCRIPT_DIR / "profile"))
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
TYPES = ["图片生成", "Agent 模式", "视频生成", "音乐生成", "音效生成", "数字人", "动作模仿"]
REQUIRED_TYPE = "图片生成"

# 新版即梦点「上传参考」调用 File System Access API(showOpenFilePicker)，
# Edge+Playwright 无法拦截该系统对话框。注入脚本把它换成临时 <input type=file>，
# 其原生对话框可被 Playwright 正常接管，作为 drop 通道的兜底。
PATCH_FSA_JS = """
(() => {
  window.showOpenFilePicker = async function (opts = {}) {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = ((opts.types || []).map(t => (t.accept || {}).extension || '').filter(Boolean).join(',') || 'image/*');
    input.multiple = !!opts.multiple;
    input.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0;';
    document.body.appendChild(input);
    const files = await new Promise((resolve) => {
      input.addEventListener('change', () => resolve(Array.from(input.files || [])), { once: true });
      input.addEventListener('cancel', () => resolve(null), { once: true });
      input.click();
    });
    input.remove();
    if (!files || !files.length) {
      throw new DOMException('The user aborted a request.', 'AbortError');
    }
    return files.map(f => ({ name: f.name, getFile: async () => f }));
  };
})();
"""

# 主上传通道：把文件字节包成 DataTransfer，直接向参考位派发 drop 事件。
DROP_JS = """async ({sel, b64, fname, mime}) => {
  const el = document.querySelector(sel);
  if (!el) return 'no-target';
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  const file = new File([arr], fname, {type: mime});
  const dt = new DataTransfer();
  dt.items.add(file);
  const r = el.getBoundingClientRect();
  const opts = {bubbles: true, cancelable: true, dataTransfer: dt,
                clientX: r.x + r.width / 2, clientY: r.y + r.height / 2};
  el.dispatchEvent(new DragEvent('dragenter', opts));
  el.dispatchEvent(new DragEvent('dragover', opts));
  el.dispatchEvent(new DragEvent('drop', opts));
  return 'dropped';
}"""

DROP_TARGETS = ('[class*=references]', 'div.tiptap[contenteditable=true]',
                '[class*=main-frame]')
MIME_BY_EXT = {".png": "image/png", ".webp": "image/webp", ".bmp": "image/bmp",
               ".gif": "image/gif", ".tiff": "image/tiff", ".jfif": "image/jpeg"}

# 平台对参考图的审核提示：命中即跳过该轮，不白烧积分
REJECT_WORDS = ("未通过", "审核不通过", "审核未通过", "审核失败",
                "违规", "不合规", "存在风险", "内容审核", "图片审核")
LAST_REJECT = {"hit": "", "path": ""}


def log(s=""):
    print(s, flush=True)


# ---------------- 页面探测 JS ----------------

JS_EDITOR = """el => {
  const c = el.cloneNode(true);
  c.querySelectorAll('[data-rich-placeholder], .rich-placeholder-widget, [class*=placeholder]')
    .forEach(n => n.remove());
  return {chips: el.querySelectorAll('.node-reference-mention-tag').length,
          text: (c.innerText || '').replace(/\\n/g, ' ').trim()};
}"""

JS_THUMBS = """() => {
  const ed = [...document.querySelectorAll('div.tiptap[contenteditable=true]')]
    .sort((a, b) => b.getBoundingClientRect().top - a.getBoundingClientRect().top)[0];
  if (!ed) return [];
  const r0 = ed.getBoundingClientRect();
  const out = [];
  document.querySelectorAll('[class*=reference-item] img, [class*=reference-upload] img')
    .forEach(img => {
      const r = img.getBoundingClientRect();
      if (r.width < 20 || !img.src) return;
      // 输入栏区域内、且不在输入框矩形里 = 参考条缩略图
      if (r.top < r0.top - 120) return;
      if (r.left >= r0.left - 6 && r.top >= r0.top - 6 && r.top <= r0.bottom + 6) return;
      // up = 「上传参考」入口卡片自身的图，不能算进参考图计数
      out.push({src: img.src, x: Math.round(r.left), y: Math.round(r.top),
                up: !!(img.closest && img.closest('[class*=reference-upload]'))});
    });
  return out;
}"""

# 清空输入区参考图：新版优先 reference-item 内的「移除」按钮，
# 旧版回退到相对输入框行带定位的 remove-button。
JS_CLEAR_REF = """() => {
  for (const item of document.querySelectorAll('[class*=reference-item]')) {
    if (item.querySelector('[aria-label="资产库"]')) continue;  // 上传入口不算参考图
    const btn = item.querySelector('button[aria-label*="移除"]');
    if (btn) {
      const r = btn.getBoundingClientRect();
      if (r.width >= 3 && r.height >= 3) { btn.click(); return 1; }
    }
  }
  for (const item of document.querySelectorAll('[class*=reference-item]')) {
    for (const el of item.querySelectorAll(
        '[class*=remove], [class*=close], [class*=delete]')) {
      const r = el.getBoundingClientRect();
      if (r.width < 3 || r.height < 3) continue;
      el.click();
      return 1;
    }
  }
  const ed = [...document.querySelectorAll('div.tiptap[contenteditable=true]')]
    .sort((a, b) => b.getBoundingClientRect().top - a.getBoundingClientRect().top)[0];
  if (!ed) return 0;
  const tr = ed.getBoundingClientRect();
  let best = null, bestD = 1e9;
  for (const el of document.querySelectorAll('[class*=remove-button]')) {
    const r = el.getBoundingClientRect();
    if (r.width < 3 || r.height < 3) continue;
    if (r.top < tr.top - 200 || r.bottom > tr.bottom + 30) continue;
    if (r.left < tr.left - 600 || r.right > tr.right + 30) continue;
    const d = Math.max(tr.top - r.bottom, 0) * 10
            + Math.abs((r.left + r.width / 2) - (tr.left + tr.width / 2));
    if (d < bestD) { bestD = d; best = el; }
  }
  if (!best) return 0;
  best.click();
  return 2;
}"""

JS_STOP_BTN = """() =>
  [...document.querySelectorAll('button[aria-label]')].some(
    b => /停止生成|取消生成/.test(b.getAttribute('aria-label')))"""

# 新版登录后，模型控件不再是 .lv-select，而是输入区工具条上的
# div.control-xxxx > span.model-label-xxxx；点开后的列表是 div.model-row-xxxx。
JS_MODEL_LABEL = """() => {
  const out = [];
  for (const el of document.querySelectorAll('[class*=model-label]')) {
    const r = el.getBoundingClientRect();
    if (r.width < 10 || r.height < 10) continue;
    out.push({t: (el.innerText || '').trim().replace(/\\n/g, ' '),
              x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)});
  }
  return out;
}"""

JS_MODEL_ROWS = """(want) => {
  const vh = window.innerHeight;
  const out = [];
  [...document.querySelectorAll('[class*=model-row]')].forEach((el, i) => {
    const r = el.getBoundingClientRect();
    const t = (el.innerText || '').trim().replace(/\\n/g, ' ');
    if (!t.includes(want)) return;
    out.push({i, t, vis: r.width > 20 && r.height > 20 && r.top >= 0 && r.top <= vh});
  });
  return out;
}"""

# 平台审核提示：只在参考图/提示相关容器里找关键词，避免整页误命中
JS_REJECT = """() => {
  const parts = [], seen = new Set();
  for (const s of ['[class*=reference-item]', '[class*=references]',
                   '[class*=toast]', '[class*=notice]', '[role=alert]']) {
    document.querySelectorAll(s).forEach(n => {
      if (seen.has(n)) return;
      seen.add(n);
      const t = (n.innerText || n.getAttribute('aria-label') || '').trim();
      if (t) parts.push(t);
    });
  }
  return parts.join('\\n');
}"""

JS_CONV = """() => document.querySelectorAll('[class*=workspace-row]').length"""

JS_RESULTS = """() => {
  const out = [];
  document.querySelectorAll('img').forEach(i => {
    const s = i.src || '';
    if (s.includes('aigc_resize_m') || s.includes('aigc_resize_l')) out.push(s);
  });
  return [...new Set(out)];
}"""

JS_RESULT_CARDS = """() => {
  const eds = [...document.querySelectorAll('div.tiptap[contenteditable=true]')]
    .sort((a, b) => b.getBoundingClientRect().top - a.getBoundingClientRect().top);
  const er = eds.length ? eds[0].getBoundingClientRect() : null;
  const out = [];
  document.querySelectorAll('img').forEach(img => {
    const s = img.src || '';
    if (!s.includes('aigc_resize')) return;
    const r = img.getBoundingClientRect();
    if (r.width < 60 || r.height < 60) return;
    // 输入栏附近的属于参考条/预览，不算结果卡片
    if (er && r.top > er.top - 220 && r.top < er.bottom + 220) return;
    out.push({src: s, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)});
  });
  return out;
}"""

JS_RESULT_CARDS_LOOSE = """() => {
  const out = [];
  document.querySelectorAll('img').forEach(img => {
    const s = img.src || '';
    if (!s.includes('aigc_resize')) return;
    const r = img.getBoundingClientRect();
    if (r.width < 60 || r.height < 60) return;
    out.push({src: s, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)});
  });
  return out;
}"""

# 兜底：结果 URL 不再带 aigc_resize 标记时，改用几何判定挑结果卡片。
# 以输入框为锚：输入框上下 220px 内是参考条/预览，输入框下方 40px 以后是运营位。
JS_RESULT_CARDS_GEOM = """() => {
  const eds = [...document.querySelectorAll('div.tiptap[contenteditable=true]')]
    .sort((a, b) => b.getBoundingClientRect().top - a.getBoundingClientRect().top);
  const er = eds.length ? eds[0].getBoundingClientRect() : null;
  const out = [];
  document.querySelectorAll('img').forEach(img => {
    const s = img.src || '';
    if (!s || s.startsWith('data:') || s.startsWith('blob:')) return;
    const r = img.getBoundingClientRect();
    if (r.width < 120 || r.height < 120) return;
    if (er && r.bottom > er.top - 220 && r.top < er.bottom + 220) return;
    if (er && r.top > er.bottom + 40) return;
    const a = img.closest('a[href]');
    const href = a ? (a.getAttribute('href') || a.href || '') : '';
    if (/activity|banner|promo|recommend/i.test(href)) return;
    if (img.closest('[class*=banner],[class*=activity],[class*=promo],[class*=recommend]')) return;
    out.push({src: s, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)});
  });
  return out;
}"""

JS_DOWNLOAD_BTN = """() => {
  const b = [...document.querySelectorAll('button')]
    .filter(x => ((x.innerText || '').trim() === '下载') && x.getBoundingClientRect().width > 4);
  if (!b.length) return null;
  const r = b[0].getBoundingClientRect();
  return {x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)};
}"""

# 预览(详情)页状态：dl = 右上角「下载」按钮坐标；open = 是否处于大图预览页。
# 只认屏幕右半区、顶栏附近的「下载」，避免误点结果卡片上的同名文字。
JS_PREVIEW_STATE = """() => {
  const vw = window.innerWidth;
  let dl = null, bestScore = 1e9;
  for (const el of document.querySelectorAll('button, a, div, span')) {
    if ((el.innerText || '').trim() !== '下载') continue;
    const r = el.getBoundingClientRect();
    if (r.width < 6 || r.height < 6 || r.width > 260 || r.height > 90) continue;
    if (r.top < 0 || r.top > 150 || r.left < vw * 0.45) continue;
    const s = r.width * r.height;
    if (s < bestScore) {
      bestScore = s;
      dl = {x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)};
    }
  }
  let open = !!dl;
  if (!open) {
    // 兜底标志：详情页独有文案（生成主页不存在），防止「下载」被弹窗遮挡时误判
    for (const t of ['重新编辑', '再次生成', '去画布编辑', '用作参考图']) {
      for (const el of document.querySelectorAll('div, span, button')) {
        if ((el.innerText || '').trim() !== t) continue;
        const r = el.getBoundingClientRect();
        if (r.width > 10 && r.height > 10) { open = true; break; }
      }
      if (open) break;
    }
  }
  return {dl: dl, open: open};
}"""

# 退出大图按钮候选：侧边栏右缘紧邻的顶栏图标按钮（即 ← 退出键）
JS_BACK_CANDIDATES = """() => {
  const vw = window.innerWidth;
  let S = -1;
  const leaf = [...document.querySelectorAll('span, div, a')].find(
    el => el.children.length === 0 && (el.innerText || '').trim() === '探索');
  if (leaf) {
    let n = leaf;
    while (n && n.parentElement) {
      n = n.parentElement;
      const r = n.getBoundingClientRect();
      if (r.height > window.innerHeight * 0.6 && r.left <= 2) { S = r.right; break; }
    }
  }
  const lo = S > 0 ? S + 6 : vw * 0.10;
  const hi = S > 0 ? S + 240 : vw * 0.45;
  const out = [];
  for (const el of document.querySelectorAll('button, [role=button], div, span, i, svg')) {
    if ((el.innerText || '').trim()) continue;
    const tag = el.tagName.toLowerCase();
    if (!((el.querySelector && el.querySelector('svg')) || tag === 'svg')) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 12 || r.height < 12 || r.width > 90 || r.height > 90) continue;
    if (r.top < 0 || r.top > 150) continue;
    const cx = r.left + r.width / 2;
    if (cx < lo || cx > hi) continue;
    out.push({x: Math.round(cx), y: Math.round(r.top + r.height / 2)});
  }
  out.sort((a, b) => a.x - b.x);
  const ded = [];
  for (const c of out) {
    if (!ded.some(d => Math.abs(d.x - c.x) < 12 && Math.abs(d.y - c.y) < 12)) ded.push(c);
  }
  return ded;
}"""

JS_CREDITS = """() => {
  const txt = (sel) => {
    const el = document.querySelector(sel);
    return el ? (el.innerText || '').trim() : '';
  };
  // 右上角积分：credit-amount-text 最准，拿不到就退到容器/锚点
  const raw = txt('[class*=credit-amount-text]') || txt('[class*=credit-amount-container]')
              || txt('[class*=compact-credit-display-anchor]');
  let balance = null;
  const m = (raw || '').replace(/[\\s,，]/g, '').match(/(\\d+(?:\\.\\d+)?)/);
  if (m) balance = parseInt(m[1], 10);
  // 输入栏右侧的「1/张」就是这次生成要扣多少积分
  const price = txt('[class*=actual-credits]') || txt('[class*=credit-price-display]');
  let per = null;
  const pm = (price || '').match(/(\\d+)\\s*\\/\\s*张/);
  if (pm) per = parseInt(pm[1], 10);
  return {balance, per, raw, price};
}"""

# 创作类型/模型选择器定位。
# 旧版按「视口中线以下」过滤，新版输入区固定在页面上半部（选择器 top≈368），
# 窗口一高就被全部滤掉，导致类型识别不到、整轮中止。
# 改为锚定到可见输入框所在的工具栏行带；带内没有结果时退回宽松版。
JS_TYPESEL = """() => {
  const eds = [...document.querySelectorAll('div.tiptap[contenteditable=true]')]
    .map(e => e.getBoundingClientRect())
    .filter(r => r.width > 10 && r.height > 10);
  eds.sort((a, b) => b.top - a.top);
  const er = eds[0] || null;
  const out = [];
  document.querySelectorAll('.lv-select').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width < 40 || r.height < 16 || r.height > 60) return;
    if (r.top < 0 || r.left < 0) return;
    if (er) {
      const inBand = r.top >= er.top - 90 && r.top <= er.bottom + 160;
      // 只按纵向行带判定：类型选择器排在输入框左边界之外，加横向约束会把它漏掉
      if (!inBand) return;
    }
    const t = (el.innerText || '').trim().replace(/\\n/g, ' ');
    if (!t || t.length > 24) return;
    out.push({t, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)});
  });
  out.sort((a, b) => a.x - b.x);
  return out;
}"""

JS_TYPESEL_LOOSE = """() => {
  const out = [];
  document.querySelectorAll('.lv-select').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width < 40 || r.height < 16 || r.height > 60) return;
    if (r.top < 0 || r.left < 0) return;
    const t = (el.innerText || '').trim().replace(/\\n/g, ' ');
    if (!t || t.length > 24) return;
    out.push({t, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)});
  });
  out.sort((a, b) => a.x - b.x);
  return out;
}"""

JS_DEL_THUMB = """() => {
  const ed = [...document.querySelectorAll('div.tiptap[contenteditable=true]')]
    .sort((a, b) => b.getBoundingClientRect().top - a.getBoundingClientRect().top)[0];
  if (!ed) return -1;
  const r0 = ed.getBoundingClientRect();
  let best = null, bestD = 1e9;
  for (const el of document.querySelectorAll('[class*=remove-button]')) {
    const r = el.getBoundingClientRect();
    if (r.width < 3 || r.height < 3) continue;
    if (r.top < r0.top - 200 || r.bottom > r0.bottom + 30) continue;
    if (r.left < r0.left - 600 || r.right > r0.right + 30) continue;
    const d = Math.abs((r.left + r.width / 2) - (r0.left + r0.width / 2));
    if (d < bestD) { bestD = d; best = el; }
  }
  if (!best) return -1;
  const r = best.getBoundingClientRect();
  best.click();
  return {x: r.left + r.width / 2, y: r.top + r.height / 2};
}"""


# ---------------- 基础操作 ----------------

def editor(page):
    """输入栏的 contenteditable（取最靠下的一个）"""
    ce = page.locator("div.tiptap[contenteditable=true]")
    best, besty = None, -1
    for i in range(ce.count()):
        try:
            if not ce.nth(i).is_visible():
                continue
            b = ce.nth(i).bounding_box()
            if b and b["y"] > besty:
                best, besty = ce.nth(i), b["y"]
        except Exception:
            continue
    return best, (besty if besty > 0 else 0)


def editor_info(page):
    ed, _ = editor(page)
    if ed is None:
        return {"chips": 0, "text": ""}
    try:
        return ed.evaluate(JS_EDITOR)
    except Exception:
        return {"chips": 0, "text": ""}


def thumbs(page):
    try:
        return page.evaluate(JS_THUMBS) or []
    except Exception:
        return []


def ref_thumbs(page):
    """参考条里的真实参考图（排除「上传参考」入口卡片自身）"""
    return [t for t in thumbs(page) if not t.get("up")]


def ref_count(page):
    return len(ref_thumbs(page))


def wait_until(page, pred, timeout_s, interval_ms=300):
    """轮询等待条件成立，达成即返回（替代固定等待）"""
    deadline = time.time() + timeout_s
    r = pred()
    while not r and time.time() < deadline:
        page.wait_for_timeout(interval_ms)
        r = pred()
    return r


def detect_rejection(page, logfn=log):
    """检测平台对刚上传参考图的审核提示；命中返回关键词，否则空串。"""
    try:
        txt = page.evaluate(JS_REJECT) or ""
    except Exception:
        return ""
    for w in REJECT_WORDS:
        if w in txt:
            logfn(f"    [审核] 参考图被平台标记未通过（{w}）：{txt[:80]}")
            return w
    return ""


def clear_editor(page):
    """清空输入框文字与内联@块（不影响参考条缩略图）"""
    info = editor_info(page)
    if not info.get("text") and not info.get("chips", 0):
        return True
    ed, _ = editor(page)
    if ed is None:
        return False
    for _ in range(2):
        try:
            ed.click()
            page.wait_for_timeout(100)
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
            page.wait_for_timeout(180)
        except Exception:
            pass
        if not editor_info(page).get("text") and editor_info(page).get("chips") == 0:
            return True
    try:
        ed.evaluate("el => { el.innerHTML = '<p></p>'; "
                    "el.dispatchEvent(new InputEvent('input', {bubbles: true})); }")
        page.wait_for_timeout(180)
        ed.click()
        page.keyboard.insert_text("a")
        page.keyboard.press("Backspace")
        page.wait_for_timeout(150)
    except Exception:
        pass
    return not editor_info(page).get("text")


def clear_thumbs(page, max_n=10):
    """清空输入区参考图，保证每轮只带本轮那几张。

    新版走 reference-item 内的移除按钮；旧版回退行带几何定位的 remove-button。
    每删一张都轮询到计数确实下降，避免点空。"""
    for _ in range(max_n):
        before = ref_count(page)
        if before == 0:
            break
        try:
            hit = page.evaluate(JS_CLEAR_REF)
        except Exception:
            break
        if not hit:
            try:
                hit = page.evaluate(JS_DEL_THUMB)
            except Exception:
                hit = -1
            if hit == -1 or not hit:
                break
            page.wait_for_timeout(150)
            if ref_thumbs(page):
                page.mouse.move(hit["x"], hit["y"])
                page.wait_for_timeout(120)
                page.mouse.click(hit["x"], hit["y"])
        if not wait_until(page, lambda: ref_count(page) < before, 1.2, 150):
            break
    return ref_count(page)


def current_creation_type(page):
    """页面上当前的创作类型文本，读不到返回空串。"""
    try:
        sel = page.evaluate(JS_TYPESEL) or page.evaluate(JS_TYPESEL_LOOSE) or []
    except Exception:
        return ""
    return next((s["t"] for s in sel if s["t"] in TYPES), "")


def page_ready(page):
    """生成页可用：可见的输入框，或可见的「上传参考」入口。"""
    try:
        ce = page.locator("div.tiptap[contenteditable=true]")
        for i in range(ce.count()):
            if ce.nth(i).is_visible():
                return True
    except Exception:
        pass
    for sel in ["[class*=reference-upload]", 'div[aria-label="上传参考"]']:
        try:
            loc = page.locator(sel)
            for i in range(loc.count()):
                if loc.nth(i).is_visible():
                    return True
        except Exception:
            continue
    return False


# 新版未登录时输入区照样渲染，但参考图上传/生成全部无效，
# 页面上留着「登录，开启创作」入口。只等输入框会把这种状态误判成就绪。
JS_LOGIN_WALL = """() => {
  const hit = (sel) => [...document.querySelectorAll(sel)].some(e => {
    const r = e.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  });
  if (hit('[class*=project-login-prompt]') || hit('[class*=login-button-wrapper]')) return true;
  const t = (document.body.innerText || '');
  return /登录，开启创作/.test(t) || (t.includes('登录领好礼') && !t.includes('积分'));
}"""


def logged_out(page):
    try:
        return bool(page.evaluate(JS_LOGIN_WALL))
    except Exception:
        return False


def wait_page_ready(page, logfn=log, max_wait_s=300):
    """等生成页可用；未登录时这里就是留给用户扫码登录的窗口。"""
    def usable():
        return page_ready(page) and not logged_out(page)

    if wait_until(page, usable, 15, 500):
        return True
    if not page_ready(page):
        logfn("  [等待] 页面还没加载出输入区，脚本继续等待。")
    else:
        logfn("  [等待] 检测到未登录（页面上有「登录，开启创作」）。")
        logfn("          请在打开的浏览器里完成即梦登录（扫码/短信），完成前脚本一直等。")
    return bool(wait_until(page, usable, max(5, max_wait_s - 15), 2000))


def ensure_creation_type(page, logfn=log, model="Seedream 4.7", gen_count=1):
    """把创作类型强制切到「图片生成」，张数切到 gen_count，模型切到 model。返回类型是否达标。"""
    def selects():
        try:
            sel = page.evaluate(JS_TYPESEL) or []
            if sel:
                return sel
            return page.evaluate(JS_TYPESEL_LOOSE) or []
        except Exception:
            return []

    for _ in range(20):
        if any(s["t"] in TYPES for s in selects()):
            break
        page.wait_for_timeout(1000)
    for _ in range(3):
        cur = next((s["t"] for s in selects() if s["t"] in TYPES), "")
        if cur == REQUIRED_TYPE:
            break
        hit = next((s for s in selects() if s["t"] in TYPES), None)
        if hit is None:
            page.wait_for_timeout(1000)
            continue
        page.mouse.click(hit["x"], hit["y"])
        page.wait_for_timeout(1000)
        try:
            page.locator(f'[class*=lv-select-option]:has-text("{REQUIRED_TYPE}")').first.click(timeout=4000)
        except Exception:
            try:
                page.get_by_text(REQUIRED_TYPE, exact=True).last.click(timeout=3000)
            except Exception:
                page.keyboard.press("Escape")
                continue
        page.wait_for_timeout(1200)
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
    cur = next((s["t"] for s in selects() if s["t"] in TYPES), "")
    logfn(f"  [类型] 创作类型 = {cur or '未识别'}")
    if cur != REQUIRED_TYPE:
        logfn(f"  [类型] 拒绝继续：只允许「{REQUIRED_TYPE}」，当前是「{cur or '未识别'}」")
        return False

    if gen_count:
        ensure_gen_count(page, gen_count, logfn)

    if not model:
        logfn("  [模型] 跳过切换（--model 传空），沿用页面当前模型")
        return True

    switch_model(page, model, logfn)
    return True


def switch_model(page, model, logfn=log):
    """切模型。新版登录后控件是 model-label + model-row 弹层，
    旧版/未登录页是 .lv-select，两种形态都认。"""
    def current():
        try:
            lab = page.evaluate(JS_MODEL_LABEL) or []
        except Exception:
            lab = []
        if lab:
            return lab[0]
        try:
            sel = page.evaluate(JS_TYPESEL) or page.evaluate(JS_TYPESEL_LOOSE) or []
        except Exception:
            sel = []
        head = model.split()[0]
        return next((s for s in sel if s["t"] not in TYPES and head in s["t"]), None) or \
            next((s for s in sel if s["t"] not in TYPES), None)

    for _ in range(3):
        m = current()
        if m is None:
            logfn("  [模型] 未找到模型选择器，沿用页面当前模型")
            return False
        if model in m["t"]:
            logfn(f"  [模型] 已是 {model}")
            return True
        try:
            page.mouse.click(m["x"], m["y"])
        except Exception as e:
            logfn(f"  [模型] 点开控件失败: {type(e).__name__}: {str(e)[:60]}")
            return False
        page.wait_for_timeout(1200)
        try:
            rows = page.evaluate(JS_MODEL_ROWS, model) or []
        except Exception:
            rows = []
        pick = next((r for r in rows if r["vis"]), None) or (rows[0] if rows else None)
        hit = False
        if pick is not None:
            try:
                # 用 nth 定位：视口外的行 Playwright 会先滚进来再点
                page.locator('[class*=model-row]').nth(pick["i"]).click(timeout=5000)
                hit = True
            except Exception:
                pass
        if not hit:
            try:
                page.locator(f'[class*=lv-select-option]:has-text("{model}")').first.click(timeout=4000)
                hit = True
            except Exception:
                try:
                    page.get_by_text(model, exact=False).last.click(timeout=3000)
                    hit = True
                except Exception as e:
                    logfn(f"  [模型] 选择失败: {type(e).__name__}: {str(e)[:60]}")
        page.wait_for_timeout(700)
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        if not hit:
            continue
    now = (current() or {}).get("t", "")
    ok = bool(now) and model in now
    logfn(f"  [模型] 目标 = {model}，当前 = {now or '未识别'}" + ("" if ok else "（未切换成功）"))
    return ok


JS_COUNT_BTN = """() => {
  const b = [...document.querySelectorAll('button')]
    .find(x => /^\\d+张$/.test((x.innerText || '').trim()));
  if (!b) return null;
  const r = b.getBoundingClientRect();
  if (r.width < 5) return null;
  return {t: (b.innerText || '').trim(),
          x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)};
}"""

JS_COUNT_GROUP = """() => {
  let g = document.querySelector('[class*=generate-count-radio-group]');
  if (!g) {
    g = [...document.querySelectorAll('[class*=lv-radio-group]')].find(el =>
      [...el.querySelectorAll('label')].some(l => /^[1-8]$/.test((l.innerText || '').trim())));
  }
  if (!g) return null;
  return [...g.querySelectorAll('label')].map(l => {
    const r = l.getBoundingClientRect();
    return {t: (l.innerText || '').trim(),
            checked: (l.className || '').includes('lv-radio-checked'),
            x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),
            w: Math.round(r.width), h: Math.round(r.height)};
  });
}"""


def ensure_gen_count(page, want, logfn=log):
    """把「选择生成数量」设成 want 张。工具栏上那个「N张」按钮点开就是一排 1..8 的数字。
    找不到按钮或数字就沿用页面当前张数，不因此中止。"""
    def btn():
        try:
            return page.evaluate(JS_COUNT_BTN)
        except Exception:
            return None

    for _ in range(3):
        b = btn()
        if b is None:
            logfn("  [张数] 未找到「N张」按钮，沿用页面当前张数")
            return False
        if b["t"] == f"{want}张":
            logfn(f"  [张数] 已是 {want} 张")
            return True
        page.mouse.click(b["x"], b["y"])
        page.wait_for_timeout(1200)
        try:
            cells = page.evaluate(JS_COUNT_GROUP) or []
        except Exception:
            cells = []
        hit = next((c for c in cells if c["t"] == str(want) and c["w"] > 4), None)
        if hit is None:
            logfn(f"  [张数] 数字组里找不到 {want}（拿到 {[c['t'] for c in cells]}），沿用当前张数")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
            return False
        page.mouse.click(hit["x"], hit["y"])
        page.wait_for_timeout(1000)
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        now = btn()
        logfn(f"  [张数] 目标 = {want} 张，当前 = {(now or {}).get('t', '未识别')}")
        if now and now["t"] == f"{want}张":
            return True
    return False


def read_credits(page, logfn=log):
    """读页面右上角的积分余额和「N/张」单价。读不到返回 (None, None)，不因此中止。"""
    # 刚登录完顶栏往往还没渲染出来，重试几轮再判定读不到
    c = {}
    for _ in range(8):
        try:
            c = page.evaluate(JS_CREDITS) or {}
        except Exception as e:
            logfn(f"  [积分] 读取失败: {type(e).__name__}: {str(e)[:80]}")
            c = {}
        if c.get("balance") is not None:
            break
        page.wait_for_timeout(1500)
    if c.get("balance") is None:
        logfn(f"  [积分] 未识别到余额（读到 {c.get('raw', '')!r}）")
    return c.get("balance"), c.get("per")


# ---------------- 上传 ----------------

def set_clipboard(paths):
    if isinstance(paths, (str, Path)):
        paths = [paths]
    args = ["powershell", "-NoProfile", "-Command",
            "Set-Clipboard -Path " + ",".join(f"'{p}'" for p in paths)]
    subprocess.run(args, capture_output=True, timeout=20)


def drop_extra_thumbs(page, want):
    """参考条多于 want 张时逐个删掉多余的（防重复传入）"""
    for _ in range(6):
        if ref_count(page) <= want:
            return
        try:
            page.evaluate(JS_DEL_THUMB)
        except Exception:
            return
        page.wait_for_timeout(200)


def clear_chips(page):
    """清掉输入框里页面自动插的 @文件名 内联块（缩略图不受影响）"""
    ed, _ = editor(page)
    for _ in range(4):
        if editor_info(page).get("chips", 0) == 0:
            return True
        try:
            if ed is not None:
                ed.click()
                page.wait_for_timeout(150)
            # 优先只选中 chip 节点删除（不影响输入框里其它内容）
            sel_ok = False
            if ed is not None:
                sel_ok = bool(ed.evaluate("""el => {
                  const chip = el.querySelector('.node-reference-mention-tag');
                  if (!chip) return false;
                  const sel = window.getSelection();
                  const range = document.createRange();
                  range.selectNode(chip);
                  sel.removeAllRanges();
                  sel.addRange(range);
                  return true;
                }"""))
            if sel_ok:
                page.keyboard.press("Backspace")
                page.wait_for_timeout(250)
                if editor_info(page).get("chips", 0) == 0:
                    return True
            # 兜底：全选删除（清空阶段输入框本应无其它内容）
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
            page.wait_for_timeout(250)
        except Exception:
            continue
    return editor_info(page).get("chips", 0) == 0


def upload_one(page, img_path, timeout=15, logfn=log):
    """上传一张图到参考条；不等 CDN（转链统一在发送前等待），返回是否成功"""
    n0 = ref_count(page)
    set_clipboard(img_path)
    page.wait_for_timeout(150)
    for attempt in range(2):
        if attempt:
            set_clipboard(img_path)
            page.wait_for_timeout(250)
        ed, _ = editor(page)
        if ed is not None:
            ed.click()
        page.wait_for_timeout(120)
        page.keyboard.press("Control+V")
        t0 = time.time()
        while time.time() - t0 < timeout:
            page.wait_for_timeout(250)
            if ref_count(page) > n0:
                break
        if ref_count(page) > n0:
            break
    if ref_count(page) <= n0:
        logfn(f"    [图] {Path(img_path).name} 上传失败")
        return False
    drop_extra_thumbs(page, n0 + 1)
    logfn(f"    [图] {Path(img_path).name} 已进参考条")
    return True


def drop_one(page, img_path, logfn=log, timeout=12):
    """新版主通道：把文件字节包成 DataTransfer，直接向参考位派发 drop。

    不需要任何文件对话框，因此不受「上传参考」改用 File System Access API 的影响。
    逐个候选落点尝试，成功判据是参考位计数递增。"""
    fp = Path(img_path)
    try:
        b64 = base64.b64encode(fp.read_bytes()).decode()
    except Exception as e:
        logfn(f"    [图] 读文件失败 {fp.name}: {type(e).__name__}: {str(e)[:80]}")
        return False
    mime = MIME_BY_EXT.get(fp.suffix.lower(), "image/jpeg")
    n0 = ref_count(page)
    for sel in DROP_TARGETS:
        try:
            if page.locator(sel).count() == 0:
                continue
            page.evaluate(DROP_JS, {"sel": sel, "b64": b64,
                                    "fname": fp.name, "mime": mime})
        except Exception:
            continue
        if wait_until(page, lambda: ref_count(page) > n0, timeout, 300):
            logfn(f"    [图] {fp.name} 已 drop 进参考条")
            return True
    return False


def chooser_upload(page, paths, logfn=log):
    """兜底一：点「上传参考」接住文件选择器，一次传入多张。

    新版这里弹的是系统对话框，Playwright 接不住；配合 PATCH_FSA_JS
    把 showOpenFilePicker 换成临时 <input type=file> 后才可接管。"""
    n0 = ref_count(page)
    want = n0 + len(paths)
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass
    for sel in ["[class*=reference-upload]", "[aria-label*=上传]", "[class*=upload-btn]"]:
        loc = page.locator(sel).first
        try:
            if not loc.count() or not loc.is_visible():
                continue
            with page.expect_file_chooser(timeout=2000) as fc:
                loc.click()
            fc.value.set_files([str(p) for p in paths])
            if wait_until(page, lambda: ref_count(page) >= want, 20, 250):
                logfn(f"    [图] 文件对话框一次传入 {len(paths)} 张")
                return True
            return False  # 对话框已打开但没传全，不再换选择器
        except Exception:
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            continue
    return False


def upload_refs(page, paths, logfn=log, retries=2):
    """一轮的参考图入栏：drop 主通道 → 文件对话框 → 剪贴板，逐级兜底。

    返回 True/False；命中平台审核时置 LAST_REJECT，调用方据此跳过该轮。"""
    paths = [str(p) for p in paths]
    want = len(paths)
    for attempt in range(1, retries + 1):
        got = ref_count(page)
        for p in paths[got:want]:
            if not drop_one(page, p, logfn):
                break
            got += 1
        if got >= want:
            return _finish_upload(page, paths, want, logfn)
        logfn(f"    [图] drop 只传进 {got}/{want}（第 {attempt} 次），改用兜底通道…")
        if chooser_upload(page, paths[got:want], logfn):
            return _finish_upload(page, paths, want, logfn)
        ok = True
        for p in paths[ref_count(page):want]:
            ok = upload_one(page, p, timeout=8, logfn=logfn)
            if not ok:
                break
        if ok and ref_count(page) >= want:
            return _finish_upload(page, paths, want, logfn)
        page.wait_for_timeout(1500)
    return False


def _finish_upload(page, paths, want, logfn):
    """上传成功后的统一收尾：多余的删掉、@块清掉、审核提示检查。"""
    drop_extra_thumbs(page, want)
    clear_chips(page)
    hit = detect_rejection(page)
    if hit:
        LAST_REJECT.update(hit=hit, path="|".join(str(p) for p in paths))
        return False
    logfn("    [图] 参考图就位 "
          f"{ref_count(page)}/{want}: " + ", ".join(Path(p).name for p in paths))
    return True


def upload_pair(page, a_path, b_path, logfn=log):
    """pair 模式：一轮送引用图 + 场景图两张"""
    LAST_REJECT.update(hit="", path="")
    return upload_refs(page, [a_path, b_path], logfn)


def upload_single(page, b_path, logfn=log):
    """单图模式：每轮只把场景图送进参考条，不传引用图"""
    LAST_REJECT.update(hit="", path="")
    return upload_refs(page, [b_path], logfn)


# ---------------- 提示词 / 生成 / 结果 ----------------

def wait_manual_prompt(page, idle_sec, max_wait=900):
    log(f"  请在浏览器输入框手写提示词，停手 {idle_sec}s 后自动开始…")
    t0 = time.time()
    last, last_change = "", time.time()
    while time.time() - t0 < max_wait:
        page.wait_for_timeout(500)
        cur = editor_info(page).get("text", "")
        if cur != last:
            last, last_change = cur, time.time()
        if last and time.time() - last_change >= idle_sec:
            log(f"  捕获提示词（{len(last)} 字）: {last[:60]!r}")
            return last
    return ""


def prompt_count(page, prompt):
    """提示词在整页文本中出现的次数：提交后会话区会立刻多出一张含提示词的卡片"""
    try:
        return int(page.evaluate("""p => {
          const t = (document.body.innerText || '').replace(/\\s+/g, '');
          const q = p.replace(/\\s+/g, '');
          let n = 0, i = t.indexOf(q);
          while (i !== -1 && n < 50) { n++; i = t.indexOf(q, i + q.length); }
          return n;
        }""", prompt))
    except Exception:
        return -1


def find_submit_button(page):
    """发送/生成按钮：优先新版 aria-label，回退旧版主按钮与折叠提交容器。"""
    for sel in ['button[aria-label="生成"]', "button.lv-btn-primary",
                "[class*=collapsed-submit-button-container] button"]:
        els = page.locator(sel)
        for i in range(els.count()):
            try:
                if els.nth(i).is_visible():
                    return els.nth(i)
            except Exception:
                continue
    return None


def has_stop_button(page):
    """页面出现「停止生成/取消生成」按钮 = 已进入生成中状态。"""
    try:
        return bool(page.evaluate(JS_STOP_BTN))
    except Exception:
        return False


def submitted(page, before_res, before_conv, prompt, before_pc, before_refs):
    """提交成功信号（多信号，任一命中即算已提交）：
    会话区出现含提示词的新卡片(即时) / 左侧会话数增加 / 参考图槽位被清空 /
    输入栏被清空 / 新结果图 / 出现「停止生成」按钮 / 发送按钮变灰"""
    try:
        if before_pc >= 0 and prompt_count(page, prompt) > before_pc:
            return True
        if before_conv >= 0 and int(page.evaluate(JS_CONV) or 0) > before_conv:
            return True
    except Exception:
        pass
    try:
        if ref_count(page) < before_refs:
            return True
    except Exception:
        pass
    info = editor_info(page)
    if not info.get("text") and not info.get("chips") and not ref_thumbs(page):
        return True
    try:
        if len(page.evaluate(JS_RESULTS) or []) > len(before_res):
            return True
    except Exception:
        pass
    try:
        if has_stop_button(page):
            return True
    except Exception:
        pass
    send = page.locator('button[aria-label="生成"]')
    try:
        if send.count() and not any(send.nth(i).is_enabled() for i in range(send.count())
                                    if send.nth(i).is_visible()):
            return True
    except Exception:
        pass
    return False


def click_generate(page, prompt, logfn=log):
    """点一次发送后给足 12s 确认，未确认才重试——避免盲点造成重复生成"""
    before_res = page.evaluate(JS_RESULTS) or []
    try:
        before_conv = int(page.evaluate(JS_CONV) or 0)
    except Exception:
        before_conv = -1
    before_pc = prompt_count(page, prompt)
    before_refs = ref_count(page)
    send = page.locator('button[aria-label="生成"]')
    for _ in range(25):
        try:
            if any(send.nth(i).is_enabled() for i in range(send.count())
                   if send.nth(i).is_visible()):
                break
        except Exception:
            pass
        page.wait_for_timeout(400)
    for attempt in range(3):
        clicked = False
        try:
            if attempt % 2 == 0:
                # JS DOM 点击：取重叠按钮中最后一个，绕开遮挡
                clicked = bool(page.evaluate("""() => {
                  const bs = [...document.querySelectorAll('button[aria-label="生成"]')]
                    .filter(b => b.getBoundingClientRect().width > 5);
                  if (!bs.length) return false;
                  bs[bs.length - 1].click();
                  return true;
                }"""))
            else:
                btn = find_submit_button(page)
                if btn is not None:
                    try:
                        btn.click(timeout=5000)
                        clicked = True
                    except Exception:
                        pass
        except Exception as e:
            logfn(f"  [发送] 点击异常: {e}")
        if not clicked:
            continue
        t0 = time.time()
        while time.time() - t0 < 12:
            page.wait_for_timeout(300)
            if submitted(page, before_res, before_conv, prompt, before_pc, before_refs):
                logfn(f"  [发送] 第{attempt + 1}次点击后确认已提交")
                return True
        logfn(f"  [发送] 第{attempt + 1}次点击未确认，重试")
    logfn("  [发送] 未能确认提交")
    return False


# ---------------- 结果下载 ----------------

CSV_LOCK = threading.Lock()


def result_srcs(page):
    """当前结果流里的生成图 URL 集合（JS_RESULTS 只认 aigc_resize 标记，不含输入栏参考图）"""
    try:
        urls = page.evaluate(JS_RESULTS) or []
    except Exception:
        urls = []
    if urls:
        return set(urls)
    try:
        return set(page.evaluate(JS_RESULT_CARDS_GEOM) or [])
    except Exception:
        return set()


def result_cards(page):
    """结果卡片（带中心坐标）：先严格标记版，再放宽版，最后几何兜底。"""
    for js in (JS_RESULT_CARDS, JS_RESULT_CARDS_LOOSE, JS_RESULT_CARDS_GEOM):
        try:
            cards = [c for c in (page.evaluate(js) or []) if c.get("y", 0) > 0]
        except Exception:
            cards = []
        if cards:
            return cards
    return []


def pick_best_urls(urls):
    """同一张生成结果常有多个规格（360/480/640…），按图片 ID 去重，
    每张只留最大的一档，并按规格从大到小返回"""
    best = {}
    for u in urls:
        key = img_id(u)
        s = re.search(r":(\d+):(\d+)", u)
        area = int(s.group(1)) * int(s.group(2)) if s else 0
        if key not in best or area > best[key][0]:
            best[key] = (area, u)
    return [v[1] for v in sorted(best.values(), key=lambda x: -x[0])]


def wait_new_results(page, before, want, timeout_s, logfn=log):
    """等本轮新增的结果图，至少 want 张不同的；超时则返回已经拿到的部分"""
    deadline = time.time() + timeout_s
    new = []
    while time.time() < deadline:
        # 按图片 ID 比对，不按整条 URL：同一张结果图的签名链接会随页面重渲染变化，
        # 只比 URL 会把上一轮的结果当成本轮新结果，导致落盘文件名错位一轮。
        # 用卡片在对话流里的位置判定"本轮新结果"：结果按提交顺序往下追加，
        # 最靠下的那张就是刚提交的。只跟历史 URL/ID 做差集不可靠，
        # 历史卡片会晚于基线快照渲染出来，被当成新结果，文件名就错位一轮。
        cards = result_cards(page)
        fresh = {}
        for c in cards:
            iid = img_id(c["src"])
            if iid in before:
                continue
            if iid not in fresh or c["y"] > fresh[iid]["y"]:
                fresh[iid] = c
        if len(fresh) >= want:
            newest = sorted(fresh.values(), key=lambda c: c["y"])[-want:]
            new = [c["src"] for c in newest]
            break
        page.wait_for_timeout(2000)
    before |= {img_id(c["src"]) for c in cards}
    return new[:want]


def settle_result_ids(page, logfn=log, max_wait=15):
    """结果列表在页面加载后是渐进渲染的：先等它稳定，把已经存在的结果 ID 全部记下来。
    否则历史结果会在第一轮被当成本轮的新结果下载，落盘文件名就对不上了。"""
    seen = {img_id(u) for u in result_srcs(page)}
    t0 = time.time()
    while time.time() - t0 < max_wait:
        page.wait_for_timeout(1000)
        cur = {img_id(u) for u in result_srcs(page)}
        if cur == seen:
            break
        seen = cur
    logfn(f"  [基线] 页面上已有结果图 {len(seen)} 张")
    return seen


def img_id(url):
    """结果图 URL 里的图片 ID，同一张图的各规格共用这个 ID"""
    m = re.search(r"tos-cn-i-[0-9a-z]+/([0-9a-f]{16,})", url)
    return m.group(1) if m else url


def preview_state(pg):
    try:
        return pg.evaluate(JS_PREVIEW_STATE) or {"dl": None, "open": False}
    except Exception:
        return {"dl": None, "open": False}


def preview_open(pg):
    return bool(preview_state(pg)["open"])


def preview_download_btn(pg):
    return preview_state(pg)["dl"]


def find_preview_page(ctx, prefer):
    """在所有标签页里找已打开的预览页（新版大图可能开在新标签）"""
    for pg in [prefer] + [p for p in ctx.pages if p is not prefer]:
        try:
            if preview_open(pg):
                return pg
        except Exception:
            continue
    return None


def open_preview(page, url, timeout_s=8):
    """点开结果大图，返回预览所在的 page（可能是新标签）。

    依次尝试 img 本身及其 1/2 层父容器：不同版本可点层可能在外层 div。"""
    for depth in (0, 1, 2):
        try:
            h = page.evaluate_handle("""([u, d]) => {
              let el = null;
              for (const im of document.querySelectorAll('img')) if (im.src === u) { el = im; break; }
              for (let i = 0; i < d && el; i++) el = el.parentElement;
              return el;
            }""", [url, depth])
            target = h.as_element()
        except Exception:
            target = None
        if target is None:
            continue
        try:
            target.scroll_into_view_if_needed(timeout=3000)
        except Exception:
            pass
        try:
            target.click(timeout=4000)
        except Exception:
            try:
                box = target.bounding_box()
                if not box:
                    continue
                page.mouse.click(box["x"] + box["width"] / 2,
                                 box["y"] + box["height"] / 2)
            except Exception:
                continue
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            # 误点运营卡片会新开活动页标签，发现后立刻关掉，避免污染后续判断
            for pg in list(page.context.pages):
                if pg is page:
                    continue
                try:
                    if "activity-detail" in pg.url and not preview_open(pg):
                        pg.close()
                except Exception:
                    pass
            pv = find_preview_page(page.context, page)
            if pv is not None:
                return pv
            page.wait_for_timeout(400)
    return None


def close_preview(pv, base):
    """退出大图预览：先按 Esc（实测有效），未退出再回退左上 ← 候选/后退。
    预览开在新标签时，退出后关掉该标签并切回主页面。"""
    ctx = pv.context
    done = False
    try:
        pv.keyboard.press("Escape")
        pv.wait_for_timeout(1000)
        if pv not in ctx.pages or not preview_open(pv):
            done = True
    except Exception:
        done = True
    if not done:
        try:
            cands = pv.evaluate(JS_BACK_CANDIDATES) or []
        except Exception:
            cands = []
        for c in cands[:4]:
            try:
                if pv not in ctx.pages:
                    done = True
                    break
                pv.mouse.click(c["x"], c["y"])
                pv.wait_for_timeout(900)
                if pv not in ctx.pages or not preview_open(pv):
                    done = True
                    break
            except Exception:
                done = True
                break
    if not done:
        try:
            pv.go_back(timeout=10_000)
            pv.wait_for_timeout(1200)
        except Exception:
            pass
    if pv is not base:
        try:
            if pv in ctx.pages:
                pv.close()
        except Exception:
            pass
        try:
            base.bring_to_front()
        except Exception:
            pass
    return done


def download_originals(page, urls, save_dir, stem, csv_rows, meta, logfn=log):
    """逐张点开结果卡片 → 点详情页「下载」按钮。
    这时页面会去请求 aigc_resize_mark:0:0.png（原图，几 MB），Playwright 直接落盘。
    预览档的签名覆盖了 URL 里的尺寸，改数字就 403，所以原图只能走这个 UI 通道。"""
    saved = []
    for i, u in enumerate(urls, 1):
        iid = img_id(u)
        cards = result_cards(page)
        # 最新一轮的卡片往往紧贴输入框，会被距离过滤挡掉，放宽版/几何版已在 result_cards 里兜底
        card = next((c for c in cards if img_id(c["src"]) == iid), None)
        if card is None:
            logfn(f"    [原图] 找不到结果卡片 {iid[:12]}")
            continue
        try:
            pv = open_preview(page, card["src"])
            if pv is None:
                # 按 src 找不到 img（URL 重签名）时退回点卡片坐标
                page.mouse.click(card["x"], card["y"])
                pv = None
                for _ in range(20):
                    page.wait_for_timeout(400)
                    pv = find_preview_page(page.context, page)
                    if pv is not None:
                        break
                if pv is None:
                    logfn("    [原图] 未能点开图片预览，跳过该张")
                    continue
            btn = None
            t0 = time.time()
            while time.time() - t0 < 8:
                btn = preview_download_btn(pv) or page.evaluate(JS_DOWNLOAD_BTN)
                if btn:
                    break
                pv.wait_for_timeout(400)
            if not btn:
                logfn("    [原图] 详情页没有「下载」按钮")
                close_preview(pv, page)
                continue
            with pv.expect_download(timeout=25000) as di:
                pv.mouse.click(btn["x"], btn["y"])
            dl = di.value
            fn = f"{meta['B']}.png"
            dl.save_as(str(save_dir / fn))
            saved.append(fn)
            # 预览页下载走的是 blob: 临时地址，事后无法复现；退回结果卡片上的签名 CDN 链
            src_url = dl.url
            if src_url.startswith("blob:"):
                src_url = u
            if csv_rows is not None and meta:
                with CSV_LOCK:
                    csv_rows.append(dict(meta, file=fn, url=src_url))
            logfn(f"    [原图] {fn}（{(save_dir / fn).stat().st_size // 1024} KB）")
        except Exception as e:
            logfn(f"    [原图失败] {type(e).__name__}: {str(e)[:110]}")
        finally:
            try:
                pv2 = find_preview_page(page.context, page)
                if pv2 is not None:
                    close_preview(pv2, page)
                else:
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(700)
            except Exception:
                pass
    return saved


def save_urls(page, urls, save_dir, stem, csv_rows=None, meta=None, logfn=log):
    """用页面同一会话下载：page.request 带登录 Cookie，签名链接才有效。
    即梦结果 URL 的 x-signature 覆盖了路径里的尺寸规格，换 480:480 会 403，
    所以只能存页面给出的这一档。"""
    saved = []
    for i, u in enumerate(urls, 1):
        try:
            resp = page.request.get(u, timeout=30_000)
            if not resp.ok:
                logfn(f"    [下载失败] HTTP {resp.status} {u[:70]}")
                continue
            body = resp.body()
            ct = (resp.headers.get("content-type") or "").lower()
            ext = (".jpg" if ("jpeg" in ct or "jpg" in ct)
                   else ".webp" if "webp" in ct else ".png")
            fn = f"{stem}_{i}{ext}"
            with open(save_dir / fn, "wb") as f:
                f.write(body)
            saved.append(fn)
            if csv_rows is not None and meta:
                with CSV_LOCK:
                    csv_rows.append(dict(meta, file=fn, url=u))
        except Exception as e:
            logfn(f"    [下载异常] {e}")
    return saved


# ---------------- 对话切换（生成计数上限后重开对话） ----------------

def new_conversation(page, args, logfn=log):
    """关闭当前对话并点「创作」开启新对话；等编辑框就绪才返回。
    按钮位置随即梦改版可能变化：依次尝试「创作」/「新建对话」等候选，
    最终兜底直接回生成页 URL。"""
    def ready():
        return page_ready(page)

    try:
        b = page.get_by_text("创作", exact=True).first
        if b.count():
            b.click(timeout=5000)
            page.wait_for_timeout(1500)
    except Exception as e:
        logfn(f"  [切换] 点击「创作」异常: {e}")
    for t in ["新建对话", "新对话", "开始创作"]:
        try:
            el = page.get_by_text(t).first
            if el.count() and el.is_visible():
                el.click(timeout=4000)
                logfn(f"  [切换] 已点击「{t}」")
                page.wait_for_timeout(1500)
                break
        except Exception:
            continue

    for _ in range(30):
        if ready():
            logfn("  [切换] 新对话就绪")
            return True
        page.wait_for_timeout(1000)

    # 兜底：直接回生成页 URL
    try:
        page.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(4000)
        for _ in range(30):
            if ready():
                logfn("  [切换] 新对话就绪（goto 兜底）")
                return True
            page.wait_for_timeout(1000)
    except Exception as e:
        logfn(f"  [切换] 回首页失败: {e}")
    logfn("  [切换] 警告：未检测到编辑框，将在当前页面继续")
    return False


def recover_page(ctx, page, args, logfn=log):
    """断线后把页面救回来：先复用当前标签页重新导航，失败就换一个新标签页；都失败返回 None。"""
    def usable(pg):
        try:
            pg.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
            pg.wait_for_timeout(2000)
            return wait_page_ready(pg, logfn, 60)
        except Exception as e:
            logfn(f"    [恢复] 导航失败: {type(e).__name__}: {str(e)[:80]}")
        return False

    if usable(page):
        logfn("    [恢复] 复用当前标签页")
        return page
    try:
        page.close()
    except Exception:
        pass
    try:
        fresh = ctx.new_page()
        fresh.set_default_timeout(30_000)
    except Exception as e:
        logfn(f"    [恢复] 无法新建标签页: {type(e).__name__}: {str(e)[:80]}")
        return None
    if usable(fresh):
        logfn("    [恢复] 已开新标签页")
        return fresh
    logfn("    [恢复] 新标签页也没有编辑框，放弃")
    return None


# ---------------- 主流程 ----------------

def build_pairs(a_dir, b_dir, mode, only=""):
    A = sorted(str(p) for p in a_dir.glob("*") if p.suffix.lower() in IMG_EXT)
    B = sorted(str(p) for p in b_dir.glob("*") if p.suffix.lower() in IMG_EXT)
    if only:
        # 只重跑不合适的场景：--only 传逗号分隔的文件名片段
        keys = [k.strip() for k in only.split(",") if k.strip()]
        B = [p for p in B if any(k in Path(p).name for k in keys)]
    if mode == "single":
        # 单图模式不需要引用图，images_A 空着也行
        if not B:
            log("images_B 为空")
            raise SystemExit(1)
        return [(None, b, 0, bi) for bi, b in enumerate(B, 1)]
    if not A or not B:
        log("images_A 或 images_B 为空")
        raise SystemExit(1)
    if mode == "pair":
        return [(A[i % len(A)], B[i % len(B)], i % len(A) + 1, i % len(B) + 1)
                for i in range(max(len(A), len(B)))]
    return [(a, b, ia, ib)
            for ib, b in enumerate(B, 1) for ia, a in enumerate(A, 1)]


def split_groups(rounds, group_size):
    """按场景名顺序把轮次切成组。group_size <= 0 或不够切时，整批算一组。"""
    if group_size <= 0 or group_size >= len(rounds):
        return [rounds]
    return [rounds[i:i + group_size] for i in range(0, len(rounds), group_size)]


def clone_profile(base, wid):
    """多开时克隆浏览器 profile（排除锁与缓存，加快复制、避免锁冲突）"""
    src = Path(base).resolve()
    dst = src.parent / f"{src.name}_w{wid}"
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns(
        "Singleton*", "lockfile", "*.lock", "GPUCache", "Cache", "Code Cache"))
    return dst


def capture_prompt_once(args):
    """多开模式下先在单个窗口捕获一次手写提示词，供所有实例复用"""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        kw = dict(user_data_dir=str(Path(args.profile).resolve()), headless=False,
                  args=["--start-maximized"])
        if args.browser == "msedge":
            kw["channel"] = "msedge"
        ctx = p.chromium.launch_persistent_context(**kw)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30_000)
        page.add_init_script(PATCH_FSA_JS)
        page.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
        wait_page_ready(page, log)
        pr = wait_manual_prompt(page, args.idle)
        ctx.close()
        return pr


def run_worker(wid, groups, profile_dir, args, prompt, save_dir=None, csv_rows=None):
    """一个浏览器实例跑完它那份按组切分的轮次；多开时用独立克隆 profile，跑完自动清理。
    组内不切换对话；组间（每组开头）各开一个新对话。"""
    tag = f"[W{wid + 1}]" if args.workers > 1 else ""

    def logfn(s=""):
        print(f"{tag} {s}" if s else "", flush=True)

    from playwright.sync_api import sync_playwright

    try:
        with sync_playwright() as p:
            kw = dict(user_data_dir=str(profile_dir), headless=False,
                      args=["--start-maximized"], accept_downloads=True)
            if args.browser == "msedge":
                kw["channel"] = "msedge"
            ctx = p.chromium.launch_persistent_context(**kw)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(30_000)
            page.add_init_script(PATCH_FSA_JS)

            logfn("打开页面…")
            page.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
            if not wait_page_ready(page, logfn):
                logfn("[中止] 页面始终未就绪（未登录成功，或页面结构变化），未提交任何生成")
                ctx.close()
                return
            logfn("页面就绪")
            if not ensure_creation_type(page, logfn, args.model, args.gen_count):
                logfn("[中止] 创作类型不是「图片生成」，本轮未提交任何生成")
                ctx.close()
                return

            mine = sum(len(c) for _gi, c in groups)
            per = max(1, args.gen_count)
            need = args.min_credits if args.min_credits >= 0 else mine * per
            if args.credit_check:
                balance, unit = read_credits(page, logfn)
                logfn(f"  [积分] 余额 = {balance if balance is not None else '未识别'}"
                      f"，本实例 {mine} 轮 × {per} 张"
                      f"{'，页面单价 ' + str(unit) + '/张' if unit is not None else ''}"
                      f"，门槛 {need}")
                if balance is not None and balance < need:
                    logfn(f"[积分不足] 余额 {balance} 低于所需 {need}，本实例不提交任何生成")
                    ctx.close()
                    return

            if not prompt and not args.auto_prompt:
                prompt = wait_manual_prompt(page, args.idle)
                if not prompt:
                    logfn("未捕获到提示词，退出")
                    ctx.close()
                    return
                clear_editor(page)

            multi = len(groups) > 1
            for gi, chunk in groups:
                if multi:
                    logfn("")
                    logfn(f"########## 组 {gi}/{len(groups)}（本实例 {len(chunk)} 轮）##########")
                # 组间开新对话。历史结果在页面上是懒加载的，基线快照吃不全，
                # 未渲染的旧卡片会在第一轮之后才出现并被当成本轮新结果，落盘又错位一轮；
                # 每组一个空对话可以从根上避免这个问题。组内不再开新对话。
                if args.new_chat != "never":
                    logfn("  [新对话] 本组开一个空对话，结果流里只留本组生成的图")
                    new_conversation(page, args, logfn)
                    if not ensure_creation_type(page, logfn, args.model, args.gen_count):
                        logfn("[中止] 新对话里创作类型不是「图片生成」，停止提交")
                        return
                chat_n = 0  # 当前对话已提交的次数
                seen_ids = settle_result_ids(page, logfn)
                for k, (a_path, b_path, rep, ai, bi) in enumerate(chunk, 1):
                    logfn("")
                    logfn(f"===== 组{gi} 第 {k}/{len(chunk)} 轮 =====")
                    logfn(f"  A(样本) = {Path(a_path).name if a_path else '（单图模式，无引用图）'}")
                    logfn(f"  B(场景) = {Path(b_path).name}")
                    t = current_creation_type(page)
                    if t and t != REQUIRED_TYPE:
                        logfn(f"  [类型] 本轮检测到「{t}」，尝试切回「{REQUIRED_TYPE}」")
                        if not ensure_creation_type(page, logfn, args.model, args.gen_count):
                            logfn("[中止] 无法保持「图片生成」模式，停止提交")
                            return
                    txt_path = os.path.splitext(b_path)[0] + ".txt"
                    if os.path.exists(txt_path):
                        with open(txt_path, 'r', encoding='utf-8') as fp:
                            prompt = fp.read()
                    stem = (f"B{bi:02d}_{Path(b_path).stem}__r{rep + 1}" if a_path is None
                            else f"A{ai:02d}_{Path(a_path).stem}__B{bi:02d}_{Path(b_path).stem}__r{rep + 1}")

                    clear_editor(page)
                    n = clear_thumbs(page)
                    logfn(f"  [清理] 剩余参考图 {n}")

                    uploaded = (upload_pair(page, a_path, b_path, logfn) if a_path
                                else upload_single(page, b_path, logfn))
                    if not uploaded:
                        hit = LAST_REJECT.get("hit", "")
                        if hit:
                            logfn(f"  跳过本轮：参考图被平台标记未通过（{hit}）")
                            LAST_REJECT.update(hit="", path="")
                        else:
                            logfn("  上传失败，跳过本轮")
                        continue
                    # 提示词写入前 upload_pair 已做过去重/清@块，这里直接写入
                    ed, _ = editor(page)
                    if ed is not None:
                        ed.click()
                        page.wait_for_timeout(150)
                    page.keyboard.insert_text(prompt)
                    page.wait_for_timeout(300)
                    if editor_info(page).get("chips", 0):
                        # 提示词写入后仍残留 @ 块：整体清空重写，绝不带 @ 发送
                        clear_editor(page)
                        ed, _ = editor(page)
                        if ed is not None:
                            ed.click()
                            page.wait_for_timeout(150)
                        page.keyboard.insert_text(prompt)
                        page.wait_for_timeout(200)

                    # 等所有参考图完成转链（非 blob）再发送，防止生成时漏参考图；
                    # 上传在后台进行，通常写提示词期间已转完、此处几乎不等待
                    t0 = time.time()
                    while time.time() - t0 < 5:
                        items = ref_thumbs(page)
                        if not items or all(not it["src"].startswith("blob:") for it in items):
                            break
                        page.wait_for_timeout(300)

                    seen_ids |= {img_id(u) for u in result_srcs(page)}
                    if not click_generate(page, prompt, logfn):
                        # 确认失败也立即清理，绝不让脏输入留在页面上
                        clear_editor(page)
                        clear_thumbs(page)
                        continue
                    chat_n += 1
                    limit_on = args.new_chat == "always" and args.chat_limit > 0
                    logfn(f"  [计数] 当前对话已提交 {chat_n} 次"
                          + (f"（上限 {args.chat_limit}）" if limit_on else ""))
                    # 确认提交后立即清理输入区，不拖到下一轮
                    clear_editor(page)
                    clear_thumbs(page)
                    if save_dir:
                        try:
                            new = wait_new_results(page, seen_ids, args.save_count,
                                                   args.gen_timeout, logfn)
                        except Exception as e:
                            logfn(f"    [断线] {type(e).__name__}: {str(e)[:80]}")
                            page = recover_page(ctx, page, args, logfn)
                            if page is None:
                                logfn("  [中止] 浏览器无法恢复，剩余轮次不再尝试")
                                return
                            seen_ids = settle_result_ids(page, logfn)
                            continue
                        if not new:
                            logfn("    [结果] 未捕获到新结果图（可能仍在排队，或结果区结构变化）")
                        else:
                            meta = {"A": Path(a_path).name if a_path else "",
                                    "B": Path(b_path).name, "stem": stem}
                            got = []
                            if not args.preview_only:
                                got = download_originals(page, new, save_dir, stem,
                                                         csv_rows, meta, logfn)
                            if not got:
                                logfn("    [回退] 改下载结果流里的预览档")
                                got = save_urls(page, new, save_dir, stem, csv_rows, meta, logfn)
                            logfn(f"    已下载 {len(got)} 张: {', '.join(got)}")
                    # 组内切换对话只在 --new-chat always 下发生；默认的 boundary 不切换
                    if limit_on and chat_n >= args.chat_limit and k < len(chunk):
                        logfn(f"  [切换] 已达对话上限({args.chat_limit}张)，等待本轮生成落盘…")
                        before_switch = page.evaluate(JS_RESULTS) or []
                        tw = time.time()
                        while time.time() - tw < args.close_wait:
                            page.wait_for_timeout(2000)
                            try:
                                if len(page.evaluate(JS_RESULTS) or []) > len(before_switch):
                                    break
                            except Exception:
                                break
                        logfn("  [切换] 关闭当前对话 → 点击「创作」开新对话")
                        new_conversation(page, args, logfn)
                        chat_n = 0
                        if not ensure_creation_type(page, logfn, args.model, args.gen_count):
                            logfn("[中止] 切换对话后创作类型不是「图片生成」，停止提交")
                            return
                    if k < len(chunk):
                        page.wait_for_timeout(args.delay * 1000)
                logfn(f"  [组{gi}] 本实例该组结束（{len(chunk)} 轮）")
            logfn("[完成] 本实例全部轮次结束")
    finally:
        if args.workers > 1:
            shutil.rmtree(str(profile_dir), ignore_errors=True)


def write_csv(save_dir, csv_rows):
    if not (save_dir and csv_rows):
        return
    path = save_dir / "results.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["stem", "A", "B", "file", "url"])
        w.writeheader()
        for row in csv_rows:
            w.writerow(row)
    log(f"[清单] 已写出 {path}（{len(csv_rows)} 条）")


def clear_output(save_dir):
    """开跑前清空结果目录：只删该目录下的普通文件，不递归、不删目录本身。"""
    target = save_dir.resolve()
    if target == SCRIPT_DIR.resolve() or target.parent == target:
        log(f"[清理] 目标目录不安全，跳过清空: {target}")
        return 0
    n = 0
    for p in sorted(target.iterdir()):
        if not p.is_file():
            continue
        try:
            p.unlink()
            n += 1
        except Exception as e:
            log(f"[清理] 删除失败 {p.name}: {type(e).__name__}")
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--profile", default=DEFAULT_PROFILE,
                    help="持久化浏览器 profile 目录，需已登录即梦；也可用 JIMENG_PROFILE 指定")
    ap.add_argument("--browser", default="msedge", choices=["chromium", "msedge"])
    ap.add_argument("--mode", default="single", choices=["pair", "combo", "single"],
                    help="single（默认）=每轮只输入场景图一张，不传引用图；pair=引用图+场景图两张；combo=两张全交叉")
    ap.add_argument("--model", default=os.environ.get("JIMENG_MODEL", "Seedream 4.7"),
                    help="生成模型名，按页面选项文本匹配；传空字符串则不切换模型")
    ap.add_argument("--gen-count", type=int, default=1,
                    help="每次生成几张图，对应页面上「N张」那个开关。默认 1；0=不碰页面当前张数")
    ap.add_argument("--min-credits", type=int, default=-1,
                    help="开跑前要求的最低积分。-1=自动按本实例轮数×张数估算；其他数字=自己定门槛")
    ap.add_argument("--credit-check", action=argparse.BooleanOptionalAction, default=True,
                    help="开跑前读页面右上角积分，不够就输出「积分不足」并停止提交（--no-credit-check 关掉）")
    ap.add_argument("--repeat", type=int, default=1, help="每对生成几次")
    ap.add_argument("--workers", type=int, default=3,
                    help="并行浏览器实例数，自己定；>1 时自动克隆 profile（默认 3，1=单窗口串行）")
    ap.add_argument("--prompt", default="", help="固定提示词；不传则启动后等你手写一次")
    ap.add_argument("--idle", type=int, default=10, help="手写提示词停手多少秒算写完")
    ap.add_argument("--delay", type=int, default=0, help="轮间等待秒数，0=最快")
    ap.add_argument("--group-size", type=int, default=12,
                    help="每组轮数（每个引用图配几张背景图），按场景名顺序切组；0=整批算一组。默认 12")
    ap.add_argument("--chat-limit", type=int, default=12,
                    help="仅与 --new-chat always 搭配才生效：单个对话累计提交多少次后自动关闭并"
                         "点「创作」开新对话，0=不切换。默认 12，与 --group-size 对齐")
    ap.add_argument("--close-wait", type=int, default=30,
                    help="切换前等待最后一批生成落盘的最长秒数")
    ap.add_argument("--max", type=int, default=0, help="最多跑几轮，0=全部")
    ap.add_argument("--save-dir", default=str(SCRIPT_DIR / "output"),
                    help="结果图保存目录（默认 ./output）")
    ap.add_argument("--no-download", action="store_true",
                    help="只生成不下载，结果留在页面上")
    ap.add_argument("--gen-timeout", type=int, default=180,
                    help="提交后等待结果图出现的最长秒数")
    ap.add_argument("--save-count", type=int, default=1,
                    help="每轮下载几张结果图，取规格最大的那几张（默认 1）")
    ap.add_argument("--preview-only", action="store_true",
                    help="不点详情页下载原图，只下结果流里的预览档（快，但只有几十 KB）")
    ap.add_argument("--keep-output", action="store_true",
                    help="保留 output 里的旧结果，不在开跑前清空")
    ap.add_argument("--new-chat", nargs="?", const="boundary", default="boundary",
                    choices=["boundary", "always", "never"],
                    help="对话策略。boundary（默认）=每组开头开一个新空对话，组内不切换；"
                         "always=每组开头开，且组内达到 --chat-limit 也切换；"
                         "never=全程不新开对话，沿用页面当前对话")
    ap.add_argument("--only", default="",
                    help="只跑 images_B 里文件名包含这些片段的场景，逗号分隔；用于只重跑不合适的图")
    args = ap.parse_args()
    args.workers = max(1, args.workers)

    pairs = build_pairs(SCRIPT_DIR / "images_A", SCRIPT_DIR / "images_B", args.mode, args.only)
    rounds = [(a, b, r, ai, bi) for (a, b, ai, bi) in pairs for r in range(args.repeat)]
    if args.max:
        rounds = rounds[:args.max]
    if not rounds:
        log("没有可执行的轮次")
        return
    groups = split_groups(rounds, args.group_size)
    size = args.group_size if args.group_size > 0 else len(rounds)
    log(f"计划 {len(rounds)} 轮（{len(pairs)} 对 × {args.repeat} 次）"
        f"＝ {len(groups)} 组（每组最多 {size} 轮）× {args.workers} 个实例并行")
    if args.new_chat == "boundary":
        log("对话策略：组间开新对话（每组 1 个），组内不切换")
    elif args.new_chat == "always":
        log("对话策略：组间开新对话，组内达到 --chat-limit 也切换"
            if args.chat_limit > 0 else "对话策略：组间开新对话，组内不按次数切换")
    else:
        log("对话策略：--new-chat never，全程沿用页面当前对话")

    save_dir = None
    if not args.no_download:
        save_dir = Path(args.save_dir)
        save_dir.mkdir(parents=True, exist_ok=True)
        if not args.keep_output:
            log(f"[清理] 已清空 {save_dir.resolve()}（删除 {clear_output(save_dir)} 个旧文件）")
        log(f"结果图落盘目录: {save_dir.resolve()}")
    csv_rows = []

    prompt = args.prompt
    # 每一轮的场景都自带 <stem>.txt 时，逐图提示词已经够了，不必再等你手写一次
    args.auto_prompt = all(Path(os.path.splitext(b)[0] + ".txt").exists()
                           for (_a, b, _r, _ai, _bi) in rounds)
    if not prompt and args.auto_prompt:
        log("每轮场景都有 <stem>.txt，跳过手写提示词")

    if args.workers > 1:
        # 多开：没有逐图提示词可用时，先单独捕获一次固定提示词再分发给各实例
        if not prompt and not args.auto_prompt:
            prompt = capture_prompt_once(args)
            if not prompt:
                log("未捕获到提示词，退出")
                return
        # 组间串行、组内并行：每个实例拿到各组里属于它的那一份，按组顺序跑
        per_worker = [[] for _ in range(args.workers)]
        for gi, grp in enumerate(groups, 1):
            for w in range(args.workers):
                piece = grp[w::args.workers]
                if piece:
                    per_worker[w].append((gi, piece))
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(run_worker, i, per_worker[i], clone_profile(args.profile, i),
                              args, prompt, save_dir, csv_rows)
                    for i in range(args.workers) if per_worker[i]]
            for f in concurrent.futures.as_completed(futs):
                try:
                    f.result()
                except Exception as e:
                    log(f"[worker] 实例异常: {e}")
        log("[完成] 全部实例结束")
    else:
        run_worker(0, list(enumerate(groups, 1)), Path(args.profile).resolve(),
                   args, prompt, save_dir, csv_rows)
        log("[完成] 全部轮次结束")

    write_csv(save_dir, csv_rows)


if __name__ == "__main__":
    main()

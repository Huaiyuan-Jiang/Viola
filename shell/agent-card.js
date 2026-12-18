// 干活的小人版 AI 状态格，可以直接替换 <仓库目录>/shell/agent-card.js。约定：
// 只收 name、state 两个字符串，不读文件、不发请求、不推算状态；state 原文只用 textContent 写进格子。
// 要先加载 xiaoren.js（它提供 window.XR）。
// 页面用 CSS 变量告诉它怎么画，不加新的输入：
//   --xr-size  小人边长，像素，默认 28。32 及以下是小头像版（去掉道具，右下角一个角标分五类）。
//   --xr-dir   形象 A（小屏）/ B（团子）/ C（一字眼），默认 A。
//   --xr-still 写 1 就完全不动（消息旁的旧头像用）。
// 身份：页面设 window.XR_SEATS = 项目全部席位名（按 project.json 顺序），颜色和配件就固定；没设时按第一次出现的顺序往后排，已排的不再变。
// 核心的 line 每秒都在变（「已 N 秒没有新动静」），所以只有小人状态、名字、大小、形象、静止变了才重画小人，否则只换文字，动画不会每秒从头开始。
class CreatorAgentCard extends HTMLElement {
  static get observedAttributes() { return ['name', 'state']; }
  connectedCallback() { this.draw(); }
  attributeChangedCallback() { if (this.isConnected) this.draw(); }
  draw() {
    const X = window.XR;
    const name = this.getAttribute('name') || '';
    const line = this.getAttribute('state') || '';
    let key = 'text';
    let opts = null, dir = 'A', k = 'none';
    if (X) {
      const cs = getComputedStyle(this);
      const size = Math.max(16, Math.min(240, parseFloat(cs.getPropertyValue('--xr-size')) || 28));
      const d = cs.getPropertyValue('--xr-dir').trim();
      dir = d === 'B' || d === 'C' ? d : 'A';
      const still = cs.getPropertyValue('--xr-still').trim() === '1';
      if (Array.isArray(window.XR_SEATS)) X.seats(window.XR_SEATS);
      else X.addSeats([...document.querySelectorAll('creator-agent-card')].map(c => c.getAttribute('name')).filter(Boolean));
      k = X.fromLine(line, this._k); this._k = k;
      opts = { size, name, still, title: name + '：' + (X.BY[k] ? X.BY[k].n : '') };
      key = [name, k, size, dir, still, X.seatColor(name), X.seatIdx(name)].join('|');
    }
    if (this._key === key && this._st && this._nm) { this._st.textContent = line; return; }
    this._key = key;
    this.className = 'agent';
    this.replaceChildren();
    const row = document.createElement('div'); row.className = 'r1';
    this._nm = document.createElement('b'); this._nm.className = 'agent-name'; this._nm.textContent = name;
    this._st = document.createElement('div'); this._st.className = 'r2 agent-state'; this._st.textContent = line;
    if (X) {
      const fig = document.createElement('span'); fig.className = 'agent-figure';
      // 这段 SVG 由 xiaoren.js 自己拼，里面只有固定的图形；名字只出现在 aria-label 里，已转义
      fig.innerHTML = X.svg(dir, k, opts);
      row.append(fig);
      X.watch(this);
    }
    row.append(this._nm);
    this.append(row, this._st);
  }
}
customElements.define('creator-agent-card', CreatorAgentCard);

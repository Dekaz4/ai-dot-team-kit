"""Static, offline resources bundled into the portable application."""

CSS = """
[hidden]{display:none!important}
:root{--ink:#152f35;--muted:#526b71;--teal:#007863;--line:#dce5e3;--paper:#f4f7f6;--mint:#c6f4dd}
*{box-sizing:border-box}html{color-scheme:light;scroll-padding-top:1rem}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.45 "Segoe UI",system-ui,sans-serif;overflow-wrap:anywhere}
header{background:#fff;border-bottom:1px solid var(--line)}.bar,main{width:min(1300px,94%);margin:auto}.bar,.row,.brand,footer,aside h1{display:flex;align-items:center;justify-content:space-between;gap:14px}
.bar{min-height:76px;flex-wrap:wrap;padding:15px 0}.brand{font-weight:760;font-size:22px;letter-spacing:-.8px;gap:10px}.brand>span:last-child{letter-spacing:0;color:var(--muted);font-weight:500;font-size:15px;padding-left:14px;border-left:1px solid var(--line);margin-left:5px}
.logo{display:grid;grid-template-columns:repeat(2,8px);gap:3px;padding:8px;background:#103b39;border-radius:10px}.logo i{height:8px;background:#bcf7db;border-radius:3px}.logo i:nth-child(2){background:#fbcd76;border-radius:50%}
.meta,small,footer,p,time,.outcome{font-size:13px;color:var(--muted)}main{display:grid;grid-template-columns:238px minmax(0,1fr);gap:clamp(24px,3vw,54px);padding:36px 0 50px}
h1,h2,h3,p,ol,ul{margin:0}h1{font-size:17px;letter-spacing:-.35px;padding:8px 0 18px}h1 span{font-size:12px;color:#426065;background:#e2ebea;border-radius:7px;padding:3px 9px}
h2{font-size:clamp(26px,3vw,37px);font-weight:690;line-height:1.2;letter-spacing:-1.3px}h3{font-size:18px;letter-spacing:-.55px}input{width:100%;font:inherit;font-size:14px;padding:11px 13px;border-radius:9px;border:1px solid #c6d6d3;color:var(--ink);background:white}
a:focus-visible,input:focus-visible,summary:focus-visible{outline:3px solid #168773;outline-offset:3px}nav{margin-top:14px;display:grid;gap:8px}nav a{display:grid;gap:8px;text-decoration:none;color:var(--ink);padding:15px;border-radius:12px;border:1px solid transparent}
nav a:hover{background:#e9efee}nav a[aria-current]{background:#fff;border-color:#c1d6d1;box-shadow:inset 4px 0 var(--teal)}.pill{display:inline-flex;gap:7px;align-items:center;border-radius:20px;font-size:12px;font-weight:650;white-space:nowrap;line-height:1.4;background:#e9eeee;color:#4f6668;padding:5px 10px;width:fit-content}
.pill i{height:7px;width:7px;background:currentColor;border-radius:50%}.live,.closed{background:#daf3e7;color:#096451}.paused,.expired,.alert{background:#fff0d4;color:#805010}.ready{background:#e5ecfb;color:#354d88}.alert{padding:10px 15px;border-radius:10px;margin-top:16px}
.focus{margin:23px 0 18px;background:#103c3b;color:white;padding:clamp(18px,2.6vw,32px);border-radius:19px}.focus p{color:#bed7d3}.eyebrow{font-weight:700;letter-spacing:1.55px;font-size:11px;text-transform:uppercase;color:#adedd1}.focus h3{max-width:34em;margin:16px 0 7px;font-size:clamp(21px,2.05vw,30px);font-weight:600;letter-spacing:-.85px;line-height:1.2}
code{font:12px/1.3 Consolas,monospace;color:#e2f3ed;padding:6px 10px;background:#ffffff14;border-radius:7px}code span{color:#7dc5ad}
.flow{list-style:none;padding:0;margin:26px 0 20px;display:grid;gap:9px;grid-template-columns:repeat(4,minmax(0,1fr))}.flow li{display:flex;align-items:center;gap:8px;font-weight:550;font-size:13px;color:#b9d3ce;position:relative;padding-top:13px;border-top:4px solid #49706e}.flow b{font-size:12px;font-weight:650;border-radius:50%;width:22px;height:22px;display:grid;place-items:center;background:#315b59;color:white;flex-shrink:0}
.flow .done,.flow .current{color:white;border-color:#86e1ba}.flow .done b{background:var(--mint);color:#104d3c}.flow .current{border-color:#f7c96f}.flow .current b{background:#ffdc90;color:#473614}details{border-top:1px solid #ffffff30;padding-top:15px;font-size:13px}summary{cursor:pointer;width:fit-content;color:#d4eae5;font-weight:550}details ul{padding:10px 0 0 20px;color:#e6f6f0}details li{margin:5px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,385px),1fr));gap:18px}.box{background:white;border-radius:16px;border:1px solid var(--line);padding:21px 23px 10px;min-width:0}.box p{margin-top:5px}
.people,.history{list-style:none;padding:0;margin-top:12px}.people li,.history li{display:flex;gap:12px;align-items:center;padding:15px 0;border-top:1px solid #e7eeed}.history li{gap:10px}.people strong,.history strong{font-size:14px}.people li>div,.history li>div{flex:1;min-width:0}small{display:block;margin-top:2px;font-size:12px}
.avatar{display:grid;place-items:center;background:#e0f2eb;color:#146853;border-radius:12px;font-weight:650;width:37px;height:37px;flex-shrink:0}.people li:nth-child(even) .avatar{background:#e5ecfa;color:#425485}time,.outcome{font-size:12px}time{font-variant-numeric:tabular-nums}footer{margin-top:19px}article+article{margin-top:22px}article[hidden]+article{margin-top:0}
@media(max-width:900px){main{grid-template-columns:minmax(0,1fr);gap:23px;padding-top:18px}nav{display:flex;overflow-x:auto;padding-bottom:3px}nav a{flex-shrink:0;max-width:235px}aside h1{padding-bottom:10px}.row{flex-wrap:wrap}.bar{gap:7px}}
@media(max-width:520px){.flow{grid-template-columns:1fr 1fr;gap:14px}.flow li{font-size:12px}.people li,.history li{flex-wrap:wrap;gap:8px}.box{padding:18px 13px 8px}.history li>div,.people li>div{min-width:120px}.bar,main{width:92%}time{width:100%}.meta{font-size:12px}footer{flex-wrap:wrap}}
@media print{body{background:white}aside{display:none}main{display:block}article[hidden]{display:block}article+article{break-before:page}.focus{print-color-adjust:exact}.box{break-inside:avoid}}
"""

SCRIPT = """
const links = [...document.querySelectorAll("nav a")];
const panels = [...document.querySelectorAll("article")];
const field = document.querySelector("input");
const normalize = value => value.toLowerCase().normalize("NFD").replace(/[\\u0300-\\u036f]/g, "");
function select(index) {
  panels.forEach((panel, i) => {
    panel.hidden = i !== index;
    if (i === index) links[i].setAttribute("aria-current","page");
    else links[i].removeAttribute("aria-current");
  });
  document.querySelector("#empty").hidden = index !== -1;
}
function search() {
  const query = normalize(field.value.trim());
  links.forEach((link, i) => link.hidden = !normalize(panels[i].textContent).includes(query));
  const chosen = links.findIndex(link => !link.hidden && link.hasAttribute("aria-current"));
  select(chosen === -1 ? links.findIndex(link => !link.hidden) : chosen);
}
links.forEach((link, i) => link.addEventListener("click", event => {
  event.preventDefault();
  select(i);
}));
field.addEventListener("input", search);
document.querySelector("#filter").hidden = false;
select(0);
"""

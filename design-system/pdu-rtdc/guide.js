const $ = selector => document.querySelector(selector);
const svgNS = "http://www.w3.org/2000/svg";
function shape(parent, name, attrs, label = "") {
  const el = document.createElementNS(svgNS, name);
  for (const [key,value] of Object.entries(attrs)) el.setAttribute(key, value);
  if (label) el.textContent = label;
  parent.append(el);
  return el;
}

// Decorative strata on the cover, separate from the company's artwork.
function strata() {
  const svg = $("#strata");
  svg.replaceChildren();
  const compact = matchMedia("(max-width:680px)").matches;
  for (let i = 0; i < 54; i++) {
    const start = 894 - i * 3.3;
    const y = 750 - i * 5.6;
    const d = "M-30 " + start + " C 160 " + (start-82) + " 315 " + (y+134) +
      " 520 " + (y+93) + " S 726 " + (y-94) + " 926 " + (y-15) +
      " S 1140 " + (y+73) + " 1320 " + (y-181+i*2.9);
    shape(svg, "path", {d, fill:"none", stroke:"var(--pdu-orange)",
      "stroke-width":i % 9 === 0 ? 2 : 1, opacity: i % 9 === 0 ? .9 : .29+i/100,
      transform:compact ? "translate(310 167) scale(.76 .87)" : "translate(0 60)"});
  }
}
strata();
matchMedia("(max-width:680px)").addEventListener("change",strata);

const swatchGroups = {
  core:[["PDU orange","orange"],["Ink","ink"],["Peach","peach"],["White","paper"]],
  support:[["Teal","teal"],["Blue","blue"],["Red","red"],["Yellow","yellow"]]
};
const css = getComputedStyle(document.documentElement);
for (const [group, items] of Object.entries(swatchGroups)) {
  for (const [label,token] of items) {
    const hex = css.getPropertyValue("--pdu-" + token).trim();
    const button = document.createElement("button");
    button.style.background = hex;
    button.style.color = token === "ink" ? "white" : "black";
    if (token === "orange") button.style.color = "var(--pdu-ink)";
    button.setAttribute("aria-label","Copy " + label + " " + hex);
    button.innerHTML = "<b>" + label + "</b><span>" + hex + "</span>";
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(hex);
        $("#feedback").textContent = "Copied " + label + " · " + hex;
      } catch {
        const selection = getSelection();
        selection.selectAllChildren(button.lastElementChild);
        $("#feedback").textContent = hex + " selected · Use Ctrl+C or ⌘C";
      }
    });
    $("#" + group).append(button);
  }
}

// Fictional one-minute samples, with circulation from 14:12 to 14:18.
const rop = [19,21,20,23,25,23,24,22,19,21,22,18,0,0,0,0,0,0,15,18,20,21,19,22,24,22,25,23,25,26,24.6];
let md = 2486.2;
const depth = rop.map(() => 0);
for(let i=30;i>=0;i--) { depth[i]=md; md-=rop[i]/60; }
const measures = [
  {name:"Rate of penetration",unit:"m/h",digits:1,lo:0,hi:30,values:rop},
  {name:"Measured depth",unit:"m",digits:1,lo:2476,hi:2488,values:depth},
  {name:"Weight on bit",unit:"klbf",digits:1,lo:0,hi:24,values:[14,15,16,18,17,16,18,17,15,14,16,13,0,0,0,0,0,0,9,13,16,17,15,18,19,20,18,17,19,20,18.4]},
  {name:"Standpipe pressure",unit:"psi",digits:0,lo:2400,hi:3000,values:[2790,2800,2780,2820,2845,2828,2860,2830,2810,2830,2798,2788,2650,2560,2562,2572,2561,2580,2720,2795,2825,2840,2833,2850,2840,2880,2870,2878,2890,2860,2842]}
];
const format = (m,x) => x.toLocaleString("en-US",{minimumFractionDigits:m.digits,maximumFractionDigits:m.digits});
const time = i => "14:" + String(i).padStart(2,"0");
let selected = 0;
function plot() {
  const m = measures[selected];
  const w = $("#graph").clientWidth, h = $("#graph").clientHeight;
  const x = i => 52 + (w-52) * i/30;
  const y = v => 16 + (h-32) * (m.hi-v)/(m.hi-m.lo);
  const points = m.values.map((v,i)=>x(i)+","+y(v)).join(" ");
  const graph = $("#graph");
  graph.replaceChildren();
  const svg = shape(graph,"svg",{viewBox:[0,0,w,h].join(" "),role:"img",
    "aria-labelledby":"charttitle","aria-describedby":"summary"});
  for (let j = 0; j<=3; j++) {
    const tick = m.lo + j*(m.hi-m.lo)/3;
    shape(svg,"line",{x1:52,x2:w,y1:y(tick),y2:y(tick),stroke:"var(--border)"});
    shape(svg,"text",{x:43,y:y(tick)+4,"text-anchor":"end",fill:"var(--muted)","font-size":12},tick.toLocaleString("en-US"));
  }
  shape(svg,"polygon",{points:"52,"+y(m.lo)+" "+points+" "+w+","+y(m.lo),fill:"var(--curve)",opacity:0.11});
  shape(svg,"polyline",{points,fill:"none",stroke:"var(--curve)","stroke-width":2.5,"stroke-linejoin":"round"});
  shape(svg,"circle",{cx:w-2,cy:y(m.values[30]),r:4,fill:"var(--curve)"});
}
function selectMetric(index) {
  selected=index;
  const m = measures[index];
  [...$("#readings").children].forEach((b,i)=>b.setAttribute("aria-pressed",String(i===index)));
  $("#charttitle").textContent = m.name + " (" + m.unit + ")";
  $("#summary").textContent = m.name + " ranged from " + format(m,Math.min(...m.values)) + " to " +
    format(m,Math.max(...m.values)) + " " + m.unit + ". Latest reading " + format(m,m.values[30]) + " " + m.unit + ".";
  $("#tabletitle").textContent = m.name + " · Simulated readings";
  $("#unit").textContent = m.unit;
  $("tbody").replaceChildren();
  m.values.forEach((v,i)=>{
    const row = $("tbody").insertRow();
    row.insertCell().textContent = time(i);
    row.insertCell().textContent = format(m,v);
  });
  plot();
}
measures.forEach((m,i)=>{
  const button = document.createElement("button");
  button.innerHTML = m.name + "<strong>" + format(m,m.values[30]) + " <span>" + m.unit + "</span></strong>";
  button.addEventListener("click",()=>selectMetric(i));
  $("#readings").append(button);
});
document.querySelectorAll("[data-mode]").forEach(button=>{
  button.addEventListener("click",()=>{
    $("#demo").dataset.pduTheme = button.dataset.mode;
    document.querySelectorAll("[data-mode]").forEach(b=>b.setAttribute("aria-pressed",String(b===button)));
  });
});
selectMetric(0);
new ResizeObserver(plot).observe($("#graph"));
window.addEventListener("beforeprint",plot);

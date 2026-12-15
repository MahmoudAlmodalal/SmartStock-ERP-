import { code128, datamatrix, drawingSVG } from "@bwip-js/browser";

export function printLabel(title: string, value: string) {
  // At 203 dpi leave room for quiet zones and at least two dots per module.
  const linear = code128({ bcid: "code128", text: value, scale: 1, height: 12 }, drawingSVG());
  const parse = (svg: string) => new DOMParser().parseFromString(svg, "image/svg+xml").documentElement;
  let symbol = parse(linear);
  const matrix = Number(symbol.getAttribute("viewBox")?.split(/\s+/)[2]) > 170;
  if (matrix) symbol = parse(datamatrix({ bcid: "datamatrix", text: value, scale: 1 }, drawingSVG()));
  else symbol.setAttribute("preserveAspectRatio", "none");

  const frame = document.createElement("iframe");
  frame.style.cssText = "position:fixed;left:-10000px;width:50mm;height:30mm;border:0";
  frame.title = value;
  document.body.append(frame);
  const doc = frame.contentDocument!;
  const style = doc.createElement("style");
  style.textContent = `
    @media print { @page { size: 50mm 30mm; margin: 0 } }
    body { margin:0; box-sizing:border-box; width:50mm; height:29.8mm; padding:1mm 2mm;
      display:flex; flex-direction:column; align-items:center; justify-content:space-evenly;
      color:black; background:white; text-align:center }
    div { overflow-wrap:anywhere; max-width:100%; font:bold ${title.length > 42 ? 6 : title.length > 22 ? 8 : 10}pt/1.1 Arial,sans-serif }
    strong { overflow-wrap:anywhere; max-width:100%; font:bold ${value.length > 38 ? 7 : value.length > 17 ? 9 : 12}pt/1.05 monospace }
    svg { width:${matrix ? "13mm" : "43mm"}; height:${matrix ? "13mm" : "12mm"}; margin:1mm 0 }
  `;
  doc.head.append(style);
  const caption = doc.createElement("div");
  caption.dir = "auto";
  caption.textContent = title;
  const identifier = doc.createElement("strong");
  identifier.textContent = value;
  doc.body.append(caption, symbol, identifier);
  const target = frame.contentWindow!;
  target.addEventListener("afterprint", () => frame.remove(), { once: true });
  window.setTimeout(() => frame.remove(), 120000);
  target.print();
}

{
  const dollars = n => "$" + Math.round(n).toLocaleString("en-US");

  const home = document.getElementById("home-value");
  if (home) {
    const cells = [...document.querySelectorAll("[data-rate]")];
    const total = document.getElementById("tax-total");
    const update = () => {
      const value = Math.min(Number(home.value.replace(/[^\d.]/g, "")) || 0, 1e9);
      let sum = 0;
      for (const cell of cells) {
        const tax = value / 1000 * Number(cell.dataset.rate);
        cell.textContent = dollars(tax);
        sum += tax;
      }
      total.textContent = dollars(sum);
    };
    home.addEventListener("input", update);
    home.addEventListener("change", () => {
      const value = Number(home.value.replace(/[^\d.]/g, ""));
      if (value) home.value = Math.round(value).toLocaleString("en-US");
    });
    update();
  }

  const search = document.getElementById("line-search");
  if (search) {
    const count = document.getElementById("line-count");
    const groups = [...document.querySelectorAll("details.group")];
    const rows = [...document.querySelectorAll("#lines tbody tr")].map(row => {
      const section = row.closest(".section");
      const title = section.querySelector("summary").textContent;
      return { row, section, text: (row.cells[0].textContent + " " + title).toLowerCase() };
    });
    search.addEventListener("input", () => {
      const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
      const open = new Set();
      let found = 0;
      for (const { row, section, text } of rows) {
        const match = words.every(word => text.includes(word));
        row.hidden = !match;
        if (match) { found++; open.add(section); open.add(section.parentElement); }
      }
      for (const group of groups) {
        for (const part of [group, ...group.querySelectorAll(".section")]) {
          part.hidden = !open.has(part);
          part.open = words.length > 0 && open.has(part);
        }
      }
      count.textContent = words.length ? found.toLocaleString("en-US") + (found === 1 ? " line" : " lines") : "";
    });
  }

  for (const chart of document.querySelectorAll(".chart")) {
    const points = JSON.parse(chart.dataset.points);
    const svg = chart.querySelector("svg"), cross = chart.querySelector(".cross"), tip = chart.querySelector(".tip");
    const dots = [...chart.querySelectorAll("circle")];
    const width = svg.viewBox.baseVal.width;
    let at = points.length - 1;
    const place = i => points[i].values.forEach((v, n) => {
      dots[n].setAttribute("cx", points[i].x);
      dots[n].setAttribute("cy", v[2]);
    });
    const show = i => {
      at = i;
      place(i);
      cross.removeAttribute("hidden");
      cross.setAttribute("x1", points[i].x);
      cross.setAttribute("x2", points[i].x);
      tip.replaceChildren(points[i].year, ...points[i].values.map(([name, amount]) => {
        const line = document.createElement("div"), strong = document.createElement("b");
        strong.textContent = amount;
        line.append(strong, name);
        return line;
      }));
      tip.hidden = false;
      const x = points[i].x / width * chart.clientWidth;
      tip.style.left = (x + tip.offsetWidth + 16 > chart.clientWidth ? x - tip.offsetWidth - 12 : x + 12) + "px";
    };
    const hide = () => { cross.setAttribute("hidden", ""); tip.hidden = true; place(points.length - 1); };
    const follow = event => {
      const box = svg.getBoundingClientRect(), x = (event.clientX - box.left) / box.width * width;
      show(points.reduce((best, p, i) => Math.abs(p.x - x) < Math.abs(points[best].x - x) ? i : best, 0));
    };
    chart.addEventListener("pointermove", follow);
    chart.addEventListener("pointerdown", follow);
    chart.addEventListener("pointerleave", hide);
    chart.addEventListener("focus", () => show(at));
    chart.addEventListener("blur", hide);
    chart.addEventListener("keydown", event => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
      if (step) { event.preventDefault(); show(Math.max(0, Math.min(points.length - 1, at + step))); }
    });
  }
}

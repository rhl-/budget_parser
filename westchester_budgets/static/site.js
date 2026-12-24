{
  const dollars = n => "$" + Math.round(n).toLocaleString("en-US");

  const menu = document.getElementById("menu");
  const button = document.getElementById("menu-button");
  const entries = [...menu.querySelectorAll(".entry, details")];
  button.addEventListener("click", () => {
    button.setAttribute("aria-expanded", menu.classList.toggle("shown"));
  });
  document.getElementById("menu-search").addEventListener("input", event => {
    const text = event.target.value.trim().toLowerCase();
    for (const entry of entries) entry.hidden = !entry.textContent.toLowerCase().includes(text);
  });
  const towns = entries.filter(e => e.matches(".entry"));
  const setOpen = (entry, open) => {
    entry.classList.toggle("open", open);
    entry.querySelector("button").setAttribute("aria-expanded", open);
  };
  for (const entry of towns) entry.querySelector("button").addEventListener("click", () => setOpen(entry, !entry.matches(".open")));
  // A district can serve several towns: keep open the one the reader came from.
  const label = entry => entry.querySelector(".name").textContent;
  try {
    const chosen = towns.find(e => label(e) === sessionStorage.getItem("place") && e.querySelector("[aria-current]"));
    if (chosen) for (const entry of towns) setOpen(entry, entry === chosen);
    menu.addEventListener("click", event => {
      const entry = event.target.closest("a") && event.target.closest(".entry");
      if (entry) sessionStorage.setItem("place", label(entry));
    });
  } catch { /* storage can be turned off; the first town stays open */ }
  const current = menu.querySelector(".open [aria-current], details[open] [aria-current]");
  if (current && menu.scrollHeight > menu.clientHeight) menu.scrollTop = current.offsetTop - menu.clientHeight / 2;

  const tax = document.getElementById("tax");
  if (tax) {
    const bills = JSON.parse(tax.dataset.bills);
    const home = document.getElementById("home-value"), where = document.getElementById("tax-place");
    const rows = [...tax.querySelectorAll("tbody tr")], blocks = [...tax.querySelectorAll(".split span")];
    const amount = () => {  // people also type "500k" and "$1.2 million"
      const typed = home.value.toLowerCase().replace(/[$,\s]/g, "").match(/^(\d*\.?\d+)\.?(k|thousand|m|mil|million)?$/);
      return typed ? Math.min(Number(typed[1]) * ({ k: 1e3, t: 1e3, m: 1e6 }[(typed[2] || "")[0]] || 1), 1e9) : 0;
    };
    const update = () => {
      const bill = bills[where ? where.value : 0];
      const rates = bill.parts.reduce((sum, part) => sum + part.rate, 0);
      bill.parts.forEach((part, i) => {
        if (!rows.length) {  // a page about one government shows one figure
          tax.querySelector(".levy").textContent = part.levy;
          tax.querySelector(".moved").textContent = part.moved && ", " + part.moved + " from the year before";
          return;
        }
        const [name, mine, portion] = rows[i].cells, share = part.rate / rates * 100;
        name.lastChild.data = part.name;
        mine.textContent = dollars(amount() / 1000 * part.rate);
        portion.textContent = Math.round(share) + "%";
        blocks[i].style.flexGrow = share;
        blocks[i].textContent = share >= 6 ? Math.round(share) + "%" : "";
      });
      const town = document.getElementById("tax-town");  // only on a page about one government
      if (town) town.textContent = bill.town;
      document.getElementById("tax-total").textContent = dollars(amount() / 1000 * rates);
    };
    home.addEventListener("input", update);
    home.addEventListener("change", () => { if (amount()) home.value = Math.round(amount()).toLocaleString("en-US"); });
    if (where) where.addEventListener("change", update);
    update();
  }

  const search = document.getElementById("line-search");
  if (search) {
    const count = document.getElementById("line-count");
    const groups = [...document.querySelectorAll("#lines details.group")];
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

  // Tables that show a change: the reader picks the year to compare with, and tables of the same kind follow.
  const money = n => {
    const size = Math.abs(n), mark = n < 0 ? "-" : "";
    return mark + (size >= 999950 ? "$" + (size / 1e6).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "M" : dollars(size));
  };
  const signed = n => (n > 0 ? "+" : "") + money(n);
  const percent = (now, before) => {
    if (!before) return now ? "new" : "";
    const change = (now / before - 1) * 100;
    return (change < 0 ? "" : "+") + change.toFixed(1) + "%";
  };
  const chooser = [...document.querySelectorAll(".compare")];
  const compare = (kind, end) => {
    for (const box of chooser.filter(b => b.dataset.kind === kind)) {
      const at = JSON.parse(box.dataset.years).findIndex(y => y.end === end);
      if (at < 0) continue;  // this section has no figures for that year
      const year = JSON.parse(box.dataset.years)[at];
      box.querySelector("select").value = end;
      box.querySelector(".dates").textContent = year.dates;
      const section = box.closest("section");
      const parts = [section, ...(section.id === "budget" && document.getElementById("changes") ? [document.getElementById("changes")] : [])];
      for (const part of parts) for (const name of part.querySelectorAll(".from")) name.textContent = "FY" + year.label;
      for (const row of section.querySelectorAll("tr[data-past]")) {
        const now = Number(row.dataset.now), before = JSON.parse(row.dataset.past)[at];
        row.hidden = !now && !before;
        const set = (name, text) => { const cell = row.querySelector(name); if (cell) cell.textContent = text; };
        set(".change", signed(now - before));
        set(".percent", percent(now, before));
        set(".before", (before < 0 ? "-" : "") + dollars(Math.abs(before)));
      }
      for (const group of section.querySelectorAll("details tbody")) {
        const rows = [...group.querySelectorAll("tr[data-past]")];
        if (rows.length) group.hidden = rows.every(row => row.hidden);
      }
      for (const pair of parts.slice(1).map(part => part.querySelector("[data-sections]"))) {
        const moves = JSON.parse(pair.dataset.sections).map(([name, now, past]) => [name, now, now - past[at]]);
        [...pair.querySelectorAll("tbody")].forEach((body, down) => {
          const ranked = moves.filter(m => down ? m[2] < 0 : m[2] > 0).sort((a, b) => down ? a[2] - b[2] : b[2] - a[2]).slice(0, 6);
          body.replaceChildren(...ranked.map(([name, now, change]) => {
            const row = document.createElement("tr"), title = document.createElement("th");
            title.scope = "row";
            title.textContent = name;
            row.append(title, ...[money(now), signed(change)].map(text => {
              const cell = document.createElement("td");
              cell.className = "n";
              cell.textContent = text;
              return cell;
            }));
            return row;
          }));
        });
      }
    }
  };
  for (const box of chooser) {
    const select = box.querySelector("select");
    select.disabled = false;
    select.value = select.options[0].value;  // a browser can restore an earlier choice without telling the page
    select.addEventListener("change", () => compare(box.dataset.kind, Number(select.value)));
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

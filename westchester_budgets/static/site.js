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
    document.getElementById("menu-none").textContent = entries.every(entry => entry.hidden) ? "No match" : "";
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
          tax.querySelector(".moved").textContent = part.moved && ", " + part.moved;
          return;
        }
        const [name, mine, portion] = rows[i].cells, share = part.rate / rates * 100;
        name.lastChild.data = part.name;
        mine.textContent = amount() ? dollars(amount() / 1000 * part.rate) : "";
        portion.textContent = Math.round(share) + "%";
        blocks[i].style.flexGrow = share;
        blocks[i].textContent = share >= 6 ? Math.round(share) + "%" : "";
      });
      const area = document.getElementById("tax-area");  // only on a page about one government
      if (area) area.textContent = bill.area;
      const wrong = !amount();
      document.getElementById("home-help").hidden = !wrong;
      document.querySelector("#tax .hero").hidden = wrong;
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
      count.textContent = !words.length ? "" : found ? found.toLocaleString("en-US") + (found === 1 ? " line" : " lines") : "No match";
    });
  }

  // Tables that show a change: the reader picks the year to compare with, and tables of the same kind follow.
  const money = n => {
    const size = Math.abs(n), mark = n < 0 ? "-" : "";
    return mark + (size >= 999950 ? "$" + (size / 1e6).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "M" : dollars(size));
  };
  const signed = n => (n > 0 ? "+" : "") + money(n);
  const percent = (now, before, year) => {  // the same rule as percent() in words.py
    if (!before) return now ? "none in " + year : "";
    if (before < 0 || now / before > 4) return "from " + money(before);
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
        set(".percent", percent(now, before, "FY" + year.label));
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

  const start = document.getElementById("since");
  if (start) {
    const years = JSON.parse(start.dataset.years);
    start.disabled = false;
    start.value = "0";
    start.addEventListener("change", () => {
      for (const [name, text] of Object.entries(years[start.value])) {
        for (const spot of document.querySelectorAll("#history .since-" + name)) spot.textContent = text;
      }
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

// Charts over time
{
  const make = (tag, attributes, parent) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    parent.append(node);
    return node;
  };
  const add = (tag, name, text, parent) => {
    const node = document.createElement(tag);
    if (name) node.className = name;
    node.textContent = text;
    parent.append(node);
    return node;
  };
  const DAY = 864e5, day = text => Date.parse(text + "T00:00:00Z");
  const whole = value => Math.round(value).toLocaleString("en-US");
  const write = (value, unit) => unit === "n" ? whole(value) : unit === "$" && value >= 999950 ? `$${(value / 1e6).toFixed(1)}M` : `$${whole(value)}`;
  const tick = (value, unit) => unit === "n" ? whole(value) : value >= 1e6 ? `$${value / 1e6}M` : value >= 1e3 ? `$${value / 1e3}K` : `$${value}`;
  const top = value => {  // the round number at the top of a scale
    const power = 10 ** Math.floor(Math.log10(value));
    return [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find(step => step * power >= value) * power;
  };
  const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
  const arrows = (box, move) => box.addEventListener("keydown", event => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (step) { event.preventDefault(); move(step); }
  });

  for (const box of document.querySelectorAll("[data-trend]")) {
    const { same, panels } = JSON.parse(box.dataset.trend);
    const high = panel => Math.max(...panel.years.flatMap(y => [y.value, y.prices ?? 0]));
    const shared = Math.max(...panels.map(high));
    const all = panels.flatMap(panel => panel.years);
    const start = Math.min(...all.map(y => day(y.start))), end = Math.max(...all.map(y => day(y.end))) + DAY;
    const views = panels.map(panel => {
      const cell = add("div", "", "", box);
      add("h4", "", panel.title, cell);
      return { panel, max: top(same ? shared : high(panel)), value: add("div", "value", "", cell), dates: add("div", "dates", "", cell),
               then: "prices" in panel.years[0] ? add("div", "then", "", cell) : null, svg: make("svg", { "aria-hidden": "true" }, cell) };
    });
    let moment = end - DAY;  // the day being read, so that charts with different fiscal years stay together
    const show = () => {
      for (const view of views) {
        const { years, unit } = view.panel;
        const year = years.find(y => day(y.end) >= moment) ?? years.at(-1);
        view.value.textContent = write(year.value, unit);
        view.dates.textContent = year.dates;
        if (view.then) view.then.textContent = `Inflation alone: ${write(year.prices, unit)}`;
        if (view.now) {
          view.now.setAttribute("x", view.x(day(year.start)));
          view.now.setAttribute("width", view.x(day(year.end) + DAY) - view.x(day(year.start)));
        }
      }
    };
    const draw = () => {
      for (const view of views) {
        const { svg, max, panel: { years, unit } } = view;
        const width = svg.clientWidth, height = 150, left = 50, floor = height - 20;
        if (!width) continue;
        svg.replaceChildren();
        svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
        svg.style.height = `${height}px`;
        const x = view.x = time => left + (time - start) / (end - start) * (width - left - 2);
        const y = value => floor - value / max * (floor - 10);
        for (const value of [0, max / 2, max]) {
          make("line", { class: "grid", x1: left, x2: width, y1: y(value), y2: y(value) }, svg);
          make("text", { x: left - 6, y: y(value) + 4, "text-anchor": "end" }, svg).textContent = tick(value, unit);
        }
        const axis = (label) => width < 220 ? label.replace("FY", "") : label; // both ends must fit side by side
        make("text", { x: x(day(years[0].start)), y: height - 4 }, svg).textContent = axis(years[0].label);
        make("text", { x: width - 2, y: height - 4, "text-anchor": "end" }, svg).textContent = axis(years.at(-1).label);
        view.now = make("rect", { class: "now", y: 10, height: floor - 10 }, svg);
        // Years that follow each other make one stepped line. A missing year starts a new one.
        const runs = [];
        years.forEach((year, i) => {
          if (i && day(year.start) - day(years[i - 1].end) <= DAY) runs.at(-1).push(year); else runs.push([year]);
        });
        for (const run of runs) {
          const steps = run.map(r => `L${x(day(r.start))} ${y(r.value)}H${x(day(r.end) + DAY)}`).join("").slice(1);
          make("path", { class: "area", d: `M${x(day(run[0].start))} ${floor}L${steps}V${floor}Z` }, svg);
          make("path", { class: "own", d: `M${steps}` }, svg);
        }
        if (view.then) make("polyline", { class: "middle", points: years.map(r => `${x((day(r.start) + day(r.end)) / 2)},${y(r.prices)}`).join(" ") }, svg);
        svg.onpointermove = svg.onpointerdown = event => {
          moment = clamp(start + (event.clientX - svg.getBoundingClientRect().left - left) / (width - left - 2) * (end - start), start, end - DAY);
          show();
        };
        svg.onpointerleave = () => { moment = end - DAY; show(); };
      }
      show();
    };
    arrows(box, step => { moment = clamp(moment + step * 365.25 * DAY, start, end - DAY); show(); });
    new ResizeObserver(draw).observe(box);
  }

  for (const box of document.querySelectorAll("[data-peers]")) {
    const { years, lines, middle } = JSON.parse(box.dataset.peers);
    const svg = box.querySelector("svg"), reading = box.querySelector(".reading"), own = lines.find(line => line.own);
    const max = top(Math.max(...lines.flatMap(line => line.values))), last = years.length - 1;
    let at = last;
    const rest = () => { reading.textContent = `${years[at]}: ${own.name} $${whole(own.values[at])}, middle district $${whole(middle[at])}`; };
    const draw = () => {
      const width = svg.clientWidth, narrow = width < 600, height = narrow ? 330 : 420, left = 52, right = narrow ? 8 : 130, floor = height - 26;
      if (!width) return;
      svg.replaceChildren();
      svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
      svg.style.height = `${height}px`;
      const x = i => left + i / last * (width - left - right), y = value => floor - value / max * (floor - 12);
      const points = values => values.map((value, i) => `${x(i)},${y(value)}`).join(" ");
      for (let k = 0; k <= 4; k++) {
        make("line", { class: "grid", x1: left, x2: width - right, y1: y(max * k / 4), y2: y(max * k / 4) }, svg);
        make("text", { x: left - 8, y: y(max * k / 4) + 4, "text-anchor": "end" }, svg).textContent = tick(max * k / 4, "$");
      }
      const every = narrow ? 5 : 3;
      years.forEach((year, i) => {
        if (i === last || i % every === 0 && last - i >= every * 0.8)
          make("text", { x: x(i), y: height - 5, "text-anchor": i === 0 ? "start" : i === last ? "end" : "middle" }, svg).textContent = year;
      });
      const drawn = lines.filter(line => !line.own).map(line => ({ line, path: make("polyline", { class: "other", points: points(line.values) }, svg) }));
      make("polyline", { class: "middle", points: points(middle) }, svg);
      make("polyline", { class: "own thick", points: points(own.values) }, svg);
      if (!narrow) {
        const above = own.values[last] > middle[last], a = y(own.values[last]), b = y(middle[last]), near = Math.max(0, 18 - Math.abs(a - b)) / 2;
        make("text", { x: x(last) + 10, y: a + 4 + (above ? -near : near) }, svg).textContent = "This district";
        make("text", { x: x(last) + 10, y: b + 4 + (above ? near : -near) }, svg).textContent = "Middle district";
      }
      svg.onpointermove = svg.onpointerdown = event => {
        const area = svg.getBoundingClientRect(), height = event.clientY - area.top;
        const i = clamp(Math.round((event.clientX - area.left - left) / (width - left - right) * last), 0, last);
        const nearest = lines.reduce((best, line) => Math.abs(y(line.values[i]) - height) < Math.abs(y(best.values[i]) - height) ? line : best);
        for (const { line, path } of drawn) path.classList.toggle("near", line === nearest);
        reading.textContent = `${years[i]}: ${nearest.name} $${whole(nearest.values[i])}`;
      };
      svg.onpointerleave = () => { for (const { path } of drawn) path.classList.remove("near"); at = last; rest(); };
      rest();
    };
    arrows(box, step => { at = clamp(at + step, 0, last); rest(); });
    new ResizeObserver(draw).observe(box);
  }
}

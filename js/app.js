(() => {
  "use strict";

  const STATE_URL = "data/elo_state.json";
  const VALID_TABS = new Set(["leaderboard", "hall", "rules"]);

  const app = {
    state: null,
    sortKey: "rank",
    sortDir: "asc",
    searchQuery: "",
    tierFilter: "all",
    lastFocused: null,
    tg: null,
  };

  function esc(val) {
    return String(val ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function plural(n, one, few, many) {
    const abs = Math.abs(Number(n)) % 100;
    const m = abs % 10;
    if (abs > 10 && abs < 20) return many;
    if (m > 1 && m < 5) return few;
    if (m === 1) return one;
    return many;
  }

  function fmtDelta(val) {
    const n = Number(val || 0);
    if (n > 0) return `<span class="gain num">+${n}</span>`;
    if (n < 0) return `<span class="loss num">${n}</span>`;
    return `<span class="muted num">—</span>`;
  }

  function fmtDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleDateString("ru-RU", { day: "numeric", month: "short", year: "numeric" }).replace(/\.$/, "");
  }

  function splitPlayers() {
    const all = app.state?.leaderboard || [];
    const active = [];
    const inactive = [];
    all.forEach((p) => {
      const ok = p.is_active !== undefined ? Boolean(p.is_active) : (p.season_games > 0 || p.season_tournaments > 0);
      (ok ? active : inactive).push(p);
    });
    return { active, inactive };
  }

  // --- Theme ---
  function applyTheme(theme) {
    const next = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", next);
    try { localStorage.setItem("octo_theme", next); } catch {}
    const btn = document.getElementById("theme-toggle");
    if (btn) btn.textContent = next === "dark" ? "Светлая" : "Тёмная";
    const meta = document.getElementById("meta-theme-color");
    if (meta) meta.setAttribute("content", next === "dark" ? "#161512" : "#edebe9");
    if (app.tg) {
      try {
        if (typeof app.tg.setHeaderColor === "function") app.tg.setHeaderColor(next === "dark" ? "#262421" : "#ffffff");
        if (typeof app.tg.setBackgroundColor === "function") app.tg.setBackgroundColor(next === "dark" ? "#161512" : "#edebe9");
      } catch {}
    }
  }

  function initTheme() {
    applyTheme(document.documentElement.getAttribute("data-theme") || "light");
    document.getElementById("theme-toggle").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "light";
      applyTheme(cur === "dark" ? "light" : "dark");
    });
  }

  function initTelegram() {
    const tg = window.Telegram && window.Telegram.WebApp;
    if (!tg) return;
    app.tg = tg;
    try {
      tg.ready();
      tg.expand();
      if (tg.BackButton) tg.BackButton.onClick(() => closeModal());
    } catch {}
  }

  // --- Header & Meta ---
  function renderHeader() {
    const s = app.state;
    const season = s.current_season || {};
    const { active } = splitPlayers();

    document.getElementById("season-name").textContent = season.name || "Сезон #1";
    const tgLink = document.getElementById("tg-link");
    if (s.club && s.club.telegram) tgLink.href = s.club.telegram;

    const end = season.end_date ? new Date(season.end_date).getTime() : NaN;
    let leftStr = "";
    if (!Number.isNaN(end)) {
      const days = Math.max(0, Math.floor((end - Date.now()) / 86400000));
      leftStr = `осталось ${days} ${plural(days, "день", "дня", "дней")} · `;
    }
    const g = s.stats?.total_rated_matches ?? 0;
    const t = season.tournaments_count ?? 0;
    document.getElementById("season-meta").textContent =
      `${leftStr}${active.length} ${plural(active.length, "игрок", "игрока", "игроков")} · ${g} ${plural(g, "партия", "партии", "партий")} · ${t} ${plural(t, "турнир", "турнира", "турниров")}`;

    document.getElementById("updated-at").textContent = `Обновлено ${fmtDate(s.generated_at)}`;
  }

  // --- Filters ---
  function renderFilters() {
    const wrap = document.getElementById("tier-filters");
    const { active } = splitPlayers();
    const tiers = app.state.rules?.rank_tiers || [];
    const counts = {};
    active.forEach((p) => { counts[p.rank_id] = (counts[p.rank_id] || 0) + 1; });

    const items = [
      { id: "all", title: "Все", count: active.length },
      ...tiers.map((t) => ({ id: t.id, title: t.title, count: counts[t.id] || 0 })),
    ];

    wrap.innerHTML = items.map((it) => {
      const isAct = app.tierFilter === it.id;
      const zeroCls = it.count === 0 && it.id !== "all" ? "is-zero" : "";
      return `<button type="button" class="filter-link ${isAct ? "is-active" : ""} ${zeroCls}" aria-pressed="${isAct}" data-tier="${esc(it.id)}">${esc(it.title)} <span class="filter-count">(${it.count})</span></button>`;
    }).join("");
  }

  function getFiltered() {
    const { active } = splitPlayers();
    const q = app.searchQuery.trim().toLowerCase();
    const list = active.filter((p) => {
      if (q && !p.nickname.toLowerCase().includes(q)) return false;
      if (app.tierFilter !== "all" && p.rank_id !== app.tierFilter) return false;
      return true;
    });
    const key = app.sortKey;
    const mul = app.sortDir === "asc" ? 1 : -1;
    list.sort((a, b) => {
      const av = a[key];
      const bv = b[key];
      if (typeof av === "string" || typeof bv === "string") {
        return String(av || "").localeCompare(String(bv || ""), "ru") * mul;
      }
      const d = (Number(av || 0) - Number(bv || 0)) * mul;
      return d !== 0 ? d : a.rank - b.rank;
    });
    return list;
  }

  function rankClass(r) {
    return r <= 3 ? `rank-${r}` : "";
  }

  function renderTable() {
    const tbody = document.getElementById("lb-tbody");
    const mob = document.getElementById("lb-mob-list");
    const eDesk = document.getElementById("lb-empty");
    const eMob = document.getElementById("lb-empty-mobile");

    const rows = getFiltered();
    const { inactive } = splitPlayers();

    // Update aria-sort and tiny indicator
    document.querySelectorAll("#lb-table thead th").forEach((th) => {
      const btn = th.querySelector(".th-btn");
      if (!btn) return;
      const prev = btn.querySelector(".sort-ind");
      if (prev) prev.remove();
      if (btn.dataset.sort === app.sortKey) {
        th.setAttribute("aria-sort", app.sortDir === "asc" ? "ascending" : "descending");
        const sp = document.createElement("span");
        sp.className = "sort-ind";
        sp.setAttribute("aria-hidden", "true");
        sp.textContent = app.sortDir === "asc" ? "▲" : "▼";
        btn.appendChild(sp);
      } else {
        th.setAttribute("aria-sort", "none");
      }
    });

    if (!rows.length) {
      const msg = app.tierFilter !== "all" && !app.searchQuery.trim()
        ? "В этом звании пока нет игроков."
        : "Ничего не найдено.";
      tbody.innerHTML = "";
      mob.innerHTML = "";
      eDesk.textContent = msg;
      eMob.textContent = msg;
      eDesk.hidden = false;
      eMob.hidden = false;
    } else {
      eDesk.hidden = true;
      eMob.hidden = true;

      tbody.innerHTML = rows.map((p) => {
        const cal = p.is_calibrating ? ` <span class="note-tag" title="Первые 10 партий сезона (K=40)">калибр.</span>` : "";
        const crown = p.rank <= 3 ? `♛ ` : "";
        return `
          <tr>
            <td><span class="rank-text ${rankClass(p.rank)}">${p.rank}</span></td>
            <td>
              <button type="button" class="player-link" data-player-id="${esc(p.id)}" title="${esc(p.nickname)}">${crown}${esc(p.nickname)}</button>${cal}
            </td>
            <td class="is-r"><span class="elo-num">${p.rating}</span></td>
            <td class="is-r">${fmtDelta(p.last_tournament_delta)}</td>
            <td><span class="tier-text tier--${esc(p.rank_id)}">${esc(p.rank_tier)}</span></td>
            <td class="is-c num">${p.season_wins}–${p.season_draws}–${p.season_losses}</td>
            <td class="is-r num">${p.season_winrate}%</td>
            <td class="is-r num">${p.season_scalps > 0 ? p.season_scalps : "—"}</td>
            <td class="is-r num muted">${p.all_time_peak}</td>
          </tr>
        `;
      }).join("");

      mob.innerHTML = rows.map((p) => {
        const crown = p.rank <= 3 ? `♛ ` : "";
        return `
          <li class="mob-item">
            <button type="button" class="mob-row-btn" data-player-id="${esc(p.id)}">
              <span class="mob-rank ${rankClass(p.rank)}">${p.rank}</span>
              <span class="mob-main">
                <div class="mob-nick">${crown}${esc(p.nickname)}</div>
                <div class="mob-sub">${esc(p.rank_tier)} · ${p.season_wins}–${p.season_draws}–${p.season_losses} (${p.season_winrate}%)</div>
              </span>
              <span class="mob-elo-col">
                <span class="mob-elo">${p.rating}</span>
                <span class="mob-delta">${fmtDelta(p.last_tournament_delta)}</span>
              </span>
            </button>
          </li>
        `;
      }).join("");
    }

    // Separate zero-game players
    const unrankedBox = document.getElementById("unranked-section");
    const unrankedList = document.getElementById("unranked-list");
    const q = app.searchQuery.trim().toLowerCase();
    const listInact = inactive.filter((p) => !q || p.nickname.toLowerCase().includes(q));
    if (listInact.length && app.tierFilter === "all") {
      unrankedBox.hidden = false;
      document.getElementById("unranked-heading").textContent = `Пока без зачётных партий (${listInact.length})`;
      unrankedList.innerHTML = listInact.map((p) => `
        <li>
          <button type="button" class="player-link" data-player-id="${esc(p.id)}">${esc(p.nickname)}</button>
          <span class="muted num">— · ${p.rating}</span>
        </li>
      `).join("");
    } else {
      unrankedBox.hidden = true;
    }
  }

  // --- Hall of Fame ---
  function renderHall() {
    const rec = app.state.records || {};
    const rows = [
      ["Рекордный рейтинг", rec.highest_peak],
      ["Побед над ТОП-3", rec.most_scalps],
      ["Лучшая серия побед", rec.longest_streak],
      ["Турниров сыграно", rec.most_tournaments],
    ];
    document.getElementById("records-tbody").innerHTML = rows.map(([label, d]) => `
      <tr>
        <td>${label}</td>
        <td>${d ? esc(d.nickname) : "—"}</td>
        <td class="is-r num"><strong>${d ? d.value : "—"}</strong></td>
      </tr>
    `).join("");

    const seasons = app.state.seasons_history || [];
    const box = document.getElementById("hof-list");
    if (!seasons.length) {
      box.innerHTML = `<p class="muted">Сейчас идёт первый сезон. Итоги появятся после ${esc(fmtDate(app.state.current_season?.end_date))}.</p>`;
      return;
    }
    box.innerHTML = seasons.map((s) => `
      <h4 class="doc-h">${esc(s.name)} <span class="muted" style="font-weight:400;">(${fmtDate(s.start_date)} — ${fmtDate(s.end_date)})</span></h4>
      <table class="doc-table">
        <thead><tr><th>Место</th><th>Игрок</th><th class="is-r">ELO</th><th class="is-c">В–Н–П</th><th class="is-r">%</th></tr></thead>
        <tbody>
          ${(s.top3 || []).map((w) => `
            <tr>
              <td class="${rankClass(w.rank)}">${w.rank} место</td>
              <td>${esc(w.nickname)}</td>
              <td class="is-r num"><strong>${w.final_elo}</strong></td>
              <td class="is-c num">${w.wins}–${w.draws}–${w.losses}</td>
              <td class="is-r num">${w.winrate}%</td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    `).join("");
  }

  // --- Rules tables ---
  function renderRules() {
    const tiers = app.state.rules?.rank_tiers || [];
    document.getElementById("tiers-tbody").innerHTML = tiers.slice().reverse().map((t) => {
      const range = t.max === null ? `${t.min}+` : t.min === 0 ? `до ${t.max}` : `${t.min}–${t.max}`;
      return `<tr><td><span class="tier-text tier--${esc(t.id)}">${esc(t.title)}</span></td><td class="is-r num">${range}</td></tr>`;
    }).join("");

    const achs = app.state.rules?.achievements || [];
    document.getElementById("ach-tbody").innerHTML = achs.map((a) => `
      <tr><td><strong>${esc(a.title)}</strong></td><td class="muted">${esc(a.description)}</td></tr>
    `).join("");
  }

  function updateCalc() {
    const ra = Number(document.getElementById("calc-ra").value) || 1000;
    const rb = Number(document.getElementById("calc-rb").value) || 1000;
    const k = Number(document.getElementById("calc-k").value) || 24;
    const s = Number(document.getElementById("calc-s").value);
    const bounty = document.getElementById("calc-bounty").checked && s === 1 ? 10 : 0;

    const e = 1 / (1 + 10 ** ((rb - ra) / 400));
    const next = Math.max(800, ra + Math.round(k * (s - e)) + bounty);
    const d = next - ra;

    document.getElementById("calc-expected").textContent = `${(e * 100).toFixed(1)}%`;
    const dEl = document.getElementById("calc-delta");
    dEl.textContent = `${d > 0 ? "+" : ""}${d}${bounty ? " (+10)" : ""}`;
    dEl.className = `num ${d > 0 ? "gain" : d < 0 ? "loss" : "muted"}`;
    document.getElementById("calc-new").textContent = String(next);
  }

  // --- Proportional SVG chart ---
  function renderChart(curve, wrap) {
    const pts = (curve || []).map((c) => Number(c.elo)).filter((n) => Number.isFinite(n));
    if (pts.length < 2) {
      wrap.innerHTML = `<p class="muted" style="margin:6px 0;font-size:12.5px;">Недостаточно партий для графика.</p>`;
      return;
    }
    const w = Math.max(240, Math.round(wrap.clientWidth - 14 || 560));
    const h = 96;
    const px = 8, py = 10;
    const lo = Math.min(960, ...pts) - 8;
    const hi = Math.max(1040, ...pts) + 8;
    const span = Math.max(1, hi - lo);
    const xOf = (i) => px + (i / (pts.length - 1)) * (w - px * 2);
    const yOf = (v) => h - py - ((v - lo) / span) * (h - py * 2);
    const line = pts.map((v, i) => `${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
    const y0 = yOf(1000).toFixed(1);

    wrap.innerHTML = `
      <div class="chart-meta">
        <span>Старт: ${pts[0]}</span>
        <span>Пунктир: 1000</span>
        <span>Сейчас: ${pts[pts.length - 1]}</span>
      </div>
      <svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="Динамика рейтинга">
        <line x1="${px}" y1="${y0}" x2="${w - px}" y2="${y0}" stroke="var(--line)" stroke-dasharray="4 3" stroke-width="1"/>
        <polyline points="${line}" fill="none" stroke="var(--link)" stroke-width="2" stroke-linejoin="round"/>
        <circle cx="${xOf(pts.length - 1).toFixed(1)}" cy="${yOf(pts[pts.length - 1]).toFixed(1)}" r="3.5" fill="var(--link)"/>
      </svg>
    `;
  }

  // --- Player Dossier Modal ---
  function openModal(playerId, trigger) {
    const p = (app.state.leaderboard || []).find((x) => x.id === playerId);
    if (!p) return;

    app.lastFocused = trigger || document.activeElement;
    const modal = document.getElementById("player-modal");
    const box = modal.querySelector(".modal-box");
    const body = document.getElementById("modal-body");
    const isAct = p.is_active !== undefined ? Boolean(p.is_active) : (p.season_games > 0 || p.season_tournaments > 0);
    const placeStr = isAct ? `${p.rank} место` : "без рейтинга";

    const unlocked = new Set((p.achievements || []).map((a) => a.id));
    const allAchs = app.state.rules?.achievements || [];

    const medals = (p.eternal_medals || []).length
      ? p.eternal_medals.map((m) => `<li>${m.rank} место — ${esc(m.season_name)} (${m.final_elo})</li>`).join("")
      : `<li class="muted">Медалей пока нет — они выдаются по итогам сезонов.</li>`;

    const histRows = (p.recent_matches || []).map((m) => {
      if (m.entry_type === "bonus") {
        return `<tr><td class="res-txt" style="color:var(--gold)">Бонус</td><td>${esc(m.round_name)} · <span class="muted">${esc(m.tournament_name)}</span></td><td class="is-r">${fmtDelta(m.total_delta)}</td><td class="is-r num muted">${m.elo_after}</td></tr>`;
      }
      if (m.entry_type === "forfeit") {
        return `<tr><td class="muted">Тех.</td><td>${esc(m.opponent)} · <span class="muted">${esc(m.tournament_name)}</span></td><td class="is-r muted">—</td><td class="is-r num muted">${m.elo_after}</td></tr>`;
      }
      const resMap = { W: ["gain", "В"], L: ["loss", "П"], D: ["muted", "Н"] };
      const [cls, lbl] = resMap[m.result] || ["muted", "Н"];
      const sq = m.color === "white" ? "side-w" : "side-b";
      const sideTitle = m.color === "white" ? "Белые" : "Чёрные";
      const bnt = m.bounty > 0 ? ` <span style="color:var(--gold)">(+${m.bounty} за ТОП-3)</span>` : "";
      return `
        <tr>
          <td class="res-txt ${cls}">${lbl}</td>
          <td>
            <span class="side-sq ${sq}" title="${sideTitle}"></span>${esc(m.opponent)}
            <span class="muted num">(${m.opponent_elo})</span>${bnt}
            <div class="muted" style="font-size:12px;">${esc(m.tournament_name)} · ${esc(m.round_name)} · K=${m.k_factor}</div>
          </td>
          <td class="is-r">${fmtDelta(m.total_delta)}</td>
          <td class="is-r num muted">${m.elo_after}</td>
        </tr>
      `;
    }).join("");

    body.innerHTML = `
      <div class="dossier-head">
        <div>
          <h2 id="modal-player-name">${esc(p.nickname)}</h2>
          <span class="muted">${placeStr} · <span class="tier-text tier--${esc(p.rank_id)}">${esc(p.rank_tier)}</span>${p.is_calibrating ? ` · калибровка ${p.season_games}/10` : ""}</span>
        </div>
        <div class="dossier-elo">${p.rating} <span style="font-size:14px;font-weight:500;">${fmtDelta(p.last_tournament_delta)}</span></div>
      </div>

      <table class="dossier-stats">
        <tbody>
          <tr><td>Пик за всё время</td><td class="num"><strong>${p.all_time_peak}</strong> (побед в турнирах: ${p.titles_won})</td></tr>
          <tr><td>В–Н–П в сезоне</td><td class="num">${p.season_wins}–${p.season_draws}–${p.season_losses} (всего: ${p.total_wins}–${p.total_draws}–${p.total_losses})</td></tr>
          <tr><td>Доля побед</td><td class="num">${p.season_winrate}% (всего: ${p.total_winrate}%)</td></tr>
          <tr><td>Побед над ТОП-3</td><td class="num">${p.season_scalps} (всего: ${p.total_scalps})</td></tr>
          <tr><td>Серия побед</td><td class="num">${p.win_streak} (лучшая: ${p.best_win_streak})</td></tr>
          <tr><td>Турниры</td><td class="num">${p.season_tournaments} (всего: ${p.total_tournaments})</td></tr>
        </tbody>
      </table>

      <h3 class="doc-h">Динамика рейтинга</h3>
      <div class="chart-area" id="modal-chart"></div>

      <h3 class="doc-h">Медали сезонов</h3>
      <ul class="doc-list">${medals}</ul>

      <h3 class="doc-h">Достижения (${unlocked.size} из ${allAchs.length})</h3>
      <table class="doc-table">
        <tbody>
          ${allAchs.map((a) => {
            const has = unlocked.has(a.id);
            return `<tr class="${has ? "ach-unlocked" : "ach-locked"}"><td>${esc(a.title)}</td><td>${esc(a.description)}</td><td class="is-r">${has ? "есть" : "—"}</td></tr>`;
          }).join("")}
        </tbody>
      </table>

      <h3 class="doc-h">Последние партии</h3>
      <p class="legend-line">В — победа, Н — ничья, П — поражение, Бонус — за место в турнире, Тех. — не в зачёт.</p>
      <table class="doc-table">
        <thead><tr><th>Итог</th><th>Соперник / событие</th><th class="is-r">±</th><th class="is-r">ELO</th></tr></thead>
        <tbody>${histRows || `<tr><td colspan="4" class="muted">Зачётных партий пока нет.</td></tr>`}</tbody>
      </table>
    `;

    modal.hidden = false;
    document.body.style.overflow = "hidden";
    box.scrollTop = 0;
    renderChart(p.rating_curve, document.getElementById("modal-chart"));
    box.focus();
    if (app.tg && app.tg.BackButton) app.tg.BackButton.show();
  }

  function closeModal() {
    const modal = document.getElementById("player-modal");
    if (modal.hidden) return;
    modal.hidden = true;
    document.body.style.overflow = "";
    if (app.tg && app.tg.BackButton) app.tg.BackButton.hide();
    if (app.lastFocused && typeof app.lastFocused.focus === "function") {
      app.lastFocused.focus();
      app.lastFocused = null;
    }
  }

  // --- Hash Router ---
  function normalizeTab(raw) {
    const t = String(raw || "").replace(/^#/, "").trim().toLowerCase();
    return VALID_TABS.has(t) ? t : "leaderboard";
  }

  function switchTab(raw, { updateHash = true } = {}) {
    const id = normalizeTab(raw);
    document.querySelectorAll(".nav-btn[data-tab]").forEach((btn) => {
      const act = btn.dataset.tab === id;
      btn.classList.toggle("is-active", act);
      btn.setAttribute("aria-selected", String(act));
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      const act = panel.id === `tab-${id}`;
      panel.classList.toggle("is-active", act);
      panel.hidden = !act;
    });
    if (updateHash && location.hash !== `#${id}`) {
      history.replaceState(null, "", `#${id}`);
    }
  }

  function bind() {
    document.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    document.querySelectorAll("[data-tab-link]").forEach((a) => {
      a.addEventListener("click", (e) => {
        e.preventDefault();
        switchTab(a.dataset.tabLink);
      });
    });

    window.addEventListener("hashchange", () => {
      const norm = normalizeTab(location.hash);
      if (location.hash !== `#${norm}`) history.replaceState(null, "", `#${norm}`);
      switchTab(norm, { updateHash: false });
    });

    document.getElementById("search-input").addEventListener("input", (e) => {
      app.searchQuery = e.target.value;
      renderTable();
    });

    document.getElementById("tier-filters").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-tier]");
      if (!btn) return;
      app.tierFilter = btn.dataset.tier;
      renderFilters();
      renderTable();
    });

    document.querySelector("#lb-table thead").addEventListener("click", (e) => {
      const btn = e.target.closest(".th-btn[data-sort]");
      if (!btn) return;
      const key = btn.dataset.sort;
      if (app.sortKey === key) {
        app.sortDir = app.sortDir === "asc" ? "desc" : "asc";
      } else {
        app.sortKey = key;
        app.sortDir = key === "rank" || key === "nickname" ? "asc" : "desc";
      }
      renderTable();
    });

    document.getElementById("tab-leaderboard").addEventListener("click", (e) => {
      const el = e.target.closest("[data-player-id]");
      if (el) openModal(el.dataset.playerId, el);
    });

    document.querySelectorAll("[data-close-modal]").forEach((el) => el.addEventListener("click", closeModal));

    document.addEventListener("keydown", (e) => {
      const modal = document.getElementById("player-modal");
      if (modal.hidden) return;
      if (e.key === "Escape") { closeModal(); return; }
      if (e.key === "Tab") {
        const els = modal.querySelectorAll('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), [tabindex="0"]');
        if (!els.length) return;
        const first = els[0], last = els[els.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });

    ["calc-ra", "calc-rb", "calc-k", "calc-s", "calc-bounty"].forEach((id) => {
      document.getElementById(id).addEventListener("input", updateCalc);
      document.getElementById(id).addEventListener("change", updateCalc);
    });
  }

  async function init() {
    initTelegram();
    initTheme();
    bind();
    updateCalc();

    const startTab = normalizeTab(location.hash);
    if (location.hash && location.hash !== `#${startTab}`) history.replaceState(null, "", `#${startTab}`);
    switchTab(startTab, { updateHash: false });

    try {
      const resp = await fetch(`${STATE_URL}?v=${Date.now()}`, { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      app.state = await resp.json();
      renderHeader();
      renderFilters();
      renderTable();
      renderHall();
      renderRules();
    } catch (err) {
      const b = document.getElementById("status-banner");
      b.hidden = false;
      b.textContent = `Не удалось загрузить данные рейтинга (${err.message}).`;
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();

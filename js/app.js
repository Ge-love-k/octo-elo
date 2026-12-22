(() => {
  "use strict";

  const STATE_URL = "data/elo_state.json";
  const VALID_TABS = new Set(["leaderboard", "hall", "rules"]);

  const app = {
    state: null,
    activeTab: "leaderboard",
    sortKey: "rank",
    sortDir: "asc",
    searchQuery: "",
    tierFilter: "all",
    countdownTimer: null,
    lastFocusedEl: null,
    tg: null,
  };

  // --- Cohesive Flat SVG Icon Set ---
  const ICONS = {
    crown: `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M3.5 17.5 2.5 8l5 3.6L12 5l4.5 6.6L21.5 8l-1 9.5h-17Zm0 2h17v1.8h-17v-1.8Z"/></svg>`,
    flame: `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12.5 2c1.4 2.8 4.8 4.6 5.2 8.7A6.2 6.2 0 0 1 12 18.2 6.2 6.2 0 0 1 6.3 12c0-2.1 1-4.1 2.4-5.4-.1 1.4.4 2.5 1.3 3.1C9.5 6.9 10.6 4.2 12.5 2ZM12 20a8 8 0 0 0 8-8c0-.4 0-.8-.1-1.2a8.2 8.2 0 0 1-15.8 0A8 8 0 0 0 12 20Z"/></svg>`,
    bolt: `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M13.5 2 5 13h6l-1 9 9-11.5h-6L13.5 2Z"/></svg>`,
    shield: `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 2.5 4.5 5.8v5.5c0 4.8 3.2 9.1 7.5 10.2 4.3-1.1 7.5-5.4 7.5-10.2V5.8L12 2.5Zm0 2.2 5.5 2.4v4.2c0 3.7-2.4 7.1-5.5 8.1-3.1-1-5.5-4.4-5.5-8.1V7.1L12 4.7Z"/></svg>`,
    clock: `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 2a7 7 0 1 1 0 14 7 7 0 0 1 0-14Zm-1 3v4.6l3.4 2 1-1.7-2.4-1.4V8H11Z"/></svg>`,
    medal: `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M7 2h10l-2.4 6.1a6.5 6.5 0 1 1-5.2 0L7 2Zm5 10a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9Z"/></svg>`,
  };

  function achIcon(iconKey) {
    return ICONS[iconKey] || ICONS.medal;
  }

  function escapeHtml(val) {
    return String(val ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function initials(nick) {
    const clean = String(nick || "?").replace(/[^a-zA-Zа-яА-ЯёЁ0-9]/g, "");
    return (clean.length >= 2 ? clean.slice(0, 2) : String(nick || "?").slice(0, 2)).toUpperCase();
  }

  function plural(n, one, few, many) {
    const abs = Math.abs(Number(n)) % 100;
    const mod10 = abs % 10;
    if (abs > 10 && abs < 20) return many;
    if (mod10 > 1 && mod10 < 5) return few;
    if (mod10 === 1) return one;
    return many;
  }

  function formatDelta(val) {
    const n = Number(val || 0);
    if (n > 0) return `<span class="delta delta--up">+${n}</span>`;
    if (n < 0) return `<span class="delta delta--down">${n}</span>`;
    return `<span class="delta delta--flat">0</span>`;
  }

  function formatDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleDateString("ru-RU", { day: "numeric", month: "short", year: "numeric" });
  }

  function renderTierPill(title, rankId) {
    return `<span class="tier-pill tier--${escapeHtml(rankId || "player")}">${escapeHtml(title)}</span>`;
  }

  // --- Theme Switcher ---
  function applyTheme(theme) {
    const next = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem("octo_theme", next);
    } catch {
      // Ignore storage errors
    }
    const meta = document.getElementById("meta-theme-color");
    if (meta) meta.setAttribute("content", next === "dark" ? "#14191d" : "#f7f5f0");
    if (app.tg) {
      try {
        if (typeof app.tg.setHeaderColor === "function") {
          app.tg.setHeaderColor(next === "dark" ? "#161c21" : "#ffffff");
        }
        if (typeof app.tg.setBackgroundColor === "function") {
          app.tg.setBackgroundColor(next === "dark" ? "#14191d" : "#f6f4ef");
        }
      } catch {
        // Ignore older Telegram clients
      }
    }
  }

  function initTheme() {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    applyTheme(current);
    document.getElementById("theme-toggle").addEventListener("click", () => {
      const now = document.documentElement.getAttribute("data-theme") || "light";
      applyTheme(now === "dark" ? "light" : "dark");
    });
  }

  // --- Telegram Mini App ---
  function initTelegramWebApp() {
    const tg = window.Telegram && window.Telegram.WebApp;
    if (!tg) return;
    app.tg = tg;
    try {
      tg.ready();
      tg.expand();
      if (tg.BackButton) tg.BackButton.onClick(() => closeModal());
    } catch {
      // Outside Telegram WebView
    }
  }

  // --- Season Countdown & Progress ---
  function updateSeasonClock(season) {
    const cdEl = document.getElementById("season-countdown");
    const barEl = document.getElementById("season-progress-bar");
    const start = season.start_date ? new Date(season.start_date).getTime() : NaN;
    const end = season.end_date ? new Date(season.end_date).getTime() : NaN;
    const now = Date.now();

    if (Number.isNaN(end)) {
      cdEl.textContent = "Активный сезон";
      barEl.style.width = "0%";
      return;
    }

    const leftMs = Math.max(0, end - now);
    if (leftMs === 0) {
      cdEl.textContent = "Финиш сезона";
      barEl.style.width = "100%";
      return;
    }

    const days = Math.floor(leftMs / 86400000);
    const hours = Math.floor((leftMs % 86400000) / 3600000);
    cdEl.textContent = days > 0
      ? `Осталось ${days} ${plural(days, "день", "дня", "дней")} ${hours} ч`
      : `Осталось ${hours} ч`;

    if (!Number.isNaN(start) && end > start) {
      const pct = Math.max(0, Math.min(100, ((now - start) / (end - start)) * 100));
      barEl.style.width = `${pct.toFixed(1)}%`;
    }
  }

  // --- Helpers for Active vs Unranked Players ---
  function splitPlayers() {
    const all = app.state?.leaderboard || [];
    const active = [];
    const inactive = [];
    all.forEach((p) => {
      const isAct = p.is_active !== undefined ? Boolean(p.is_active) : (p.season_games > 0 || p.season_tournaments > 0);
      if (isAct) active.push(p);
      else inactive.push(p);
    });
    return { active, inactive };
  }

  // --- Render Header & Season Strip ---
  function renderHeader() {
    const s = app.state;
    const season = s.current_season || {};
    const { active } = splitPlayers();

    document.getElementById("season-name").textContent = season.name || "Сезон #1";
    document.getElementById("club-subtitle").textContent =
      (s.club && s.club.subtitle) || "Шахматный клуб OCTOCHESS";

    const tgLink = document.getElementById("tg-link");
    if (s.club && s.club.telegram) tgLink.href = s.club.telegram;

    const games = s.stats?.total_rated_matches ?? 0;
    const tours = season.tournaments_count ?? 0;
    const avg = s.stats?.average_elo ?? 1000;
    document.getElementById("season-summary").textContent =
      `${active.length} ${plural(active.length, "участник", "участника", "участников")} в рейтинге · ` +
      `${games} ${plural(games, "партия", "партии", "партий")} · ` +
      `${tours} ${plural(tours, "турнир", "турнира", "турниров")} · средний ELO ${avg}`;

    document.getElementById("last-tournament-label").textContent = season.last_tournament_name
      ? `Обновлено после «${season.last_tournament_name}»`
      : "Сезон только начался";

    document.getElementById("updated-at").textContent = `Обновлено ${formatDate(s.generated_at)}`;

    updateSeasonClock(season);
    if (app.countdownTimer) clearInterval(app.countdownTimer);
    app.countdownTimer = setInterval(() => updateSeasonClock(season), 60000);
  }

  // --- Render TOP-3 Podium ---
  function renderPodium() {
    const grid = document.getElementById("podium-grid");
    const { active } = splitPlayers();
    const top3 = active.slice(0, 3);

    if (!top3.length) {
      grid.innerHTML = `<div class="surface-card empty-state" style="grid-column:1/-1;">Пока нет сыгранных зачётных партий.</div>`;
      return;
    }

    grid.innerHTML = top3
      .map((p) => {
        const pos = p.rank;
        return `
          <button type="button" class="podium-card podium-card--${pos}" data-player-id="${escapeHtml(p.id)}">
            <div class="podium-top">
              <span class="place-badge place-badge--${pos}">${ICONS.crown} ${pos} место</span>
              ${renderTierPill(p.rank_tier, p.rank_id)}
            </div>
            <div class="podium-player">
              <div class="avatar avatar--${pos}">${escapeHtml(initials(p.nickname))}</div>
              <div class="podium-info">
                <div class="podium-nick" title="${escapeHtml(p.nickname)}">${escapeHtml(p.nickname)}</div>
                <div class="podium-sub">${p.season_wins}–${p.season_draws}–${p.season_losses} · ${p.season_winrate}% побед</div>
              </div>
            </div>
            <div class="podium-bottom">
              <span class="podium-elo">${p.rating}</span>
              <span class="podium-sub">За турнир: ${formatDelta(p.last_tournament_delta)}</span>
            </div>
          </button>
        `;
      })
      .join("");
  }

  // --- Render Tier Filters (with player counts) ---
  function renderTierFilters() {
    const wrap = document.getElementById("tier-filters");
    const { active } = splitPlayers();
    const tiers = app.state.rules?.rank_tiers || [];

    const counts = {};
    active.forEach((p) => {
      counts[p.rank_id] = (counts[p.rank_id] || 0) + 1;
    });

    const items = [
      { id: "all", label: "Все", count: active.length },
      ...tiers.map((t) => ({ id: t.id, label: t.title, count: counts[t.id] || 0 })),
    ];

    wrap.innerHTML = items
      .map((item) => {
        const pressed = app.tierFilter === item.id;
        const emptyCls = item.count === 0 && item.id !== "all" ? "is-empty" : "";
        return `
          <button type="button"
            class="filter-pill ${pressed ? "is-active" : ""} ${emptyCls}"
            aria-pressed="${pressed}"
            data-tier="${escapeHtml(item.id)}">
            <span>${escapeHtml(item.label)}</span>
            <span class="pill-count">${item.count}</span>
          </button>
        `;
      })
      .join("");
  }

  // --- Filter & Sort ---
  function getFilteredPlayers() {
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
      const diff = (Number(av || 0) - Number(bv || 0)) * mul;
      return diff !== 0 ? diff : a.rank - b.rank;
    });
    return list;
  }

  // --- Render Leaderboard (Desktop Table + Mobile Cards + Unranked) ---
  function renderLeaderboard() {
    const tbody = document.getElementById("lb-tbody");
    const cards = document.getElementById("lb-cards");
    const emptyDesk = document.getElementById("lb-empty");
    const emptyMob = document.getElementById("lb-empty-mobile");
    const countEl = document.getElementById("table-count");

    const rows = getFilteredPlayers();
    const { active, inactive } = splitPlayers();

    countEl.textContent = rows.length === active.length
      ? `${active.length} в рейтинге`
      : `Показано ${rows.length} из ${active.length}`;

    // Sort indicator & aria-sort
    document.querySelectorAll("#lb-table thead th").forEach((th) => {
      const btn = th.querySelector(".sort-btn");
      if (!btn) return;
      const oldArrow = btn.querySelector(".sort-arrow");
      if (oldArrow) oldArrow.remove();
      if (btn.dataset.sort === app.sortKey) {
        th.setAttribute("aria-sort", app.sortDir === "asc" ? "ascending" : "descending");
        const arrow = document.createElement("span");
        arrow.className = "sort-arrow";
        arrow.setAttribute("aria-hidden", "true");
        arrow.textContent = app.sortDir === "asc" ? "▲" : "▼";
        btn.appendChild(arrow);
      } else {
        th.setAttribute("aria-sort", "none");
      }
    });

    if (!rows.length) {
      const msg = app.tierFilter !== "all" && !app.searchQuery.trim()
        ? "В этом звании пока никого нет — выберите другой фильтр."
        : "По вашему запросу игроки не найдены.";
      tbody.innerHTML = "";
      cards.innerHTML = "";
      emptyDesk.textContent = msg;
      emptyMob.textContent = msg;
      emptyDesk.hidden = false;
      emptyMob.hidden = false;
    } else {
      emptyDesk.hidden = true;
      emptyMob.hidden = true;

      tbody.innerHTML = rows
        .map((p) => {
          const crown = p.rank <= 3 ? ICONS.crown : "";
          const rankCls = p.rank <= 3 ? `rank-num--${p.rank}` : "";
          const calTag = p.is_calibrating ? `<span class="soft-tag" title="Калибровка: первые 10 партий сезона">калибровка</span>` : "";
          const streakTag = p.win_streak >= 3 ? `<span class="soft-tag soft-tag--streak" title="Серия побед подряд">серия ${p.win_streak}</span>` : "";
          return `
            <tr>
              <td><span class="rank-num ${rankCls}">${crown}${p.rank}</span></td>
              <td>
                <button type="button" class="player-open-btn" data-player-id="${escapeHtml(p.id)}">
                  <span class="avatar-sm" aria-hidden="true">${escapeHtml(initials(p.nickname))}</span>
                  <span class="player-name" title="${escapeHtml(p.nickname)}">${escapeHtml(p.nickname)}</span>
                  ${calTag}${streakTag}
                </button>
              </td>
              <td class="td-right"><span class="elo-cell">${p.rating}</span></td>
              <td class="td-right">${formatDelta(p.last_tournament_delta)}</td>
              <td>${renderTierPill(p.rank_tier, p.rank_id)}</td>
              <td class="td-center mono">${p.season_wins}–${p.season_draws}–${p.season_losses}</td>
              <td class="td-right mono">${p.season_winrate}%</td>
              <td class="td-center mono">${p.season_scalps > 0 ? p.season_scalps : "—"}</td>
              <td class="td-right mono muted">${p.all_time_peak}</td>
            </tr>
          `;
        })
        .join("");

      cards.innerHTML = rows
        .map((p) => {
          const crown = p.rank <= 3 ? `${ICONS.crown} ` : "";
          const rankCls = p.rank <= 3 ? `rank-num--${p.rank}` : "";
          const scalpsText = p.season_scalps > 0 ? `<span>Над ТОП-3: ${p.season_scalps}</span>` : "";
          return `
            <button type="button" class="player-card" data-player-id="${escapeHtml(p.id)}">
              <div class="player-card-top">
                <span class="player-card-rank ${rankCls}">${crown}${p.rank}</span>
                <span class="avatar-sm" aria-hidden="true">${escapeHtml(initials(p.nickname))}</span>
                <div class="player-card-id">
                  <div class="player-card-name">${escapeHtml(p.nickname)}</div>
                  ${renderTierPill(p.rank_tier, p.rank_id)}
                </div>
                <div class="player-card-elo">
                  <strong>${p.rating}</strong>
                  ${formatDelta(p.last_tournament_delta)}
                </div>
              </div>
              <div class="player-card-meta mono">
                <span>${p.season_wins}–${p.season_draws}–${p.season_losses}</span>
                <span>${p.season_winrate}% побед</span>
                <span>пик ${p.all_time_peak}</span>
                ${scalpsText}
              </div>
            </button>
          `;
        })
        .join("");
    }

    // Separate unranked (0-0-0) players cleanly
    const unrankedSection = document.getElementById("unranked-section");
    const unrankedList = document.getElementById("unranked-list");
    const q = app.searchQuery.trim().toLowerCase();
    const filteredInactive = inactive.filter((p) => !q || p.nickname.toLowerCase().includes(q));
    if (filteredInactive.length && app.tierFilter === "all") {
      unrankedSection.hidden = false;
      document.getElementById("unranked-heading").textContent =
        `Пока без зачётных партий (${filteredInactive.length})`;
      unrankedList.innerHTML = filteredInactive
        .map(
          (p) => `
          <button type="button" class="unranked-card" data-player-id="${escapeHtml(p.id)}">
            <span class="player-open-btn" style="padding:0;">
              <span class="avatar-sm" aria-hidden="true">${escapeHtml(initials(p.nickname))}</span>
              <span class="player-name">${escapeHtml(p.nickname)}</span>
            </span>
            <span class="mono muted" title="Стартовый рейтинг">— · ${p.rating}</span>
          </button>
        `
        )
        .join("");
    } else {
      unrankedSection.hidden = true;
    }
  }

  // --- Hall of Fame ---
  function renderHallOfFame() {
    const rec = app.state.records || {};
    const items = [
      { label: "Рекордный рейтинг", data: rec.highest_peak, suffix: "" },
      { label: "Побед над ТОП-3", data: rec.most_scalps, suffix: "" },
      { label: "Лучшая серия побед", data: rec.longest_streak, suffix: "" },
      { label: "Турниров сыграно", data: rec.most_tournaments, suffix: "" },
    ];
    document.getElementById("records-grid").innerHTML = items
      .map(
        (item) => `
        <div class="record-card">
          <div class="record-label">${item.label}</div>
          <div class="record-value">${item.data ? `${item.data.value}${item.suffix}` : "—"}</div>
          <div class="record-holder" title="${item.data ? escapeHtml(item.data.nickname) : ""}">${item.data ? escapeHtml(item.data.nickname) : "Пока нет"}</div>
        </div>
      `
      )
      .join("");

    const seasons = app.state.seasons_history || [];
    const hofList = document.getElementById("hof-list");
    if (!seasons.length) {
      const endDate = formatDate(app.state.current_season?.end_date);
      hofList.innerHTML = `
        <div class="surface-card empty-state">
          Сейчас идёт первый сезон клуба. Имена первых призёров появятся здесь после ${escapeHtml(endDate.replace(/\.$/, ""))}.
        </div>
      `;
      return;
    }

    hofList.innerHTML = seasons
      .map(
        (s) => `
        <article class="hof-card">
          <div class="hof-head">
            <h3>${escapeHtml(s.name)}</h3>
            <span class="section-note">${formatDate(s.start_date)} — ${formatDate(s.end_date)} · ${s.participants_count} участников</span>
          </div>
          <div class="hof-podium">
            ${(s.top3 || [])
              .map(
                (w) => `
                <div class="hof-winner">
                  <div class="hof-winner-top">
                    <span class="place-badge place-badge--${w.rank}">${ICONS.crown} ${w.rank} место</span>
                    <span class="mono" style="font-weight:600;">${w.final_elo}</span>
                  </div>
                  <div class="hof-winner-name">${escapeHtml(w.nickname)}</div>
                  <div class="hof-winner-meta">${w.wins}–${w.draws}–${w.losses} · ${w.winrate}% побед</div>
                </div>
              `
              )
              .join("")}
          </div>
        </article>
      `
      )
      .join("");
  }

  // --- Rules Guides (Zero raw dev IDs!) ---
  function renderRulesGuides() {
    const tiers = app.state.rules?.rank_tiers || [];
    document.getElementById("tiers-grid").innerHTML = tiers
      .slice()
      .reverse()
      .map((t) => {
        const range = t.max === null ? `${t.min}+` : t.min === 0 ? `до ${t.max}` : `${t.min}–${t.max}`;
        return `
          <div class="tier-card">
            <strong class="tier--${escapeHtml(t.id)}">${escapeHtml(t.title)}</strong>
            <span>${range}</span>
          </div>
        `;
      })
      .join("");

    const achs = app.state.rules?.achievements || [];
    document.getElementById("ach-guide-grid").innerHTML = achs
      .map(
        (a) => `
        <div class="ach-card">
          <span class="ach-icon-box">${achIcon(a.icon)}</span>
          <div>
            <strong>${escapeHtml(a.title)}</strong>
            <p>${escapeHtml(a.description)}</p>
          </div>
        </div>
      `
      )
      .join("");
  }

  function updateCalculator() {
    const ra = Number(document.getElementById("calc-ra").value) || 1000;
    const rb = Number(document.getElementById("calc-rb").value) || 1000;
    const k = Number(document.getElementById("calc-k").value) || 24;
    const s = Number(document.getElementById("calc-s").value);
    const bounty = document.getElementById("calc-bounty").checked && s === 1 ? 10 : 0;

    const expected = 1 / (1 + 10 ** ((rb - ra) / 400));
    const baseDelta = Math.round(k * (s - expected));
    const newRating = Math.max(800, ra + baseDelta + bounty);
    const totalDelta = newRating - ra;

    document.getElementById("calc-expected").textContent = `${(expected * 100).toFixed(1)}%`;
    const deltaEl = document.getElementById("calc-delta");
    deltaEl.textContent = `${totalDelta > 0 ? "+" : ""}${totalDelta}${bounty ? " (с бонусом)" : ""}`;
    deltaEl.className = totalDelta > 0 ? "gain" : totalDelta < 0 ? "loss" : "muted";
    document.getElementById("calc-new").textContent = String(newRating);
  }

  // --- Proportional Non-Squashed SVG Rating Chart ---
  function renderRatingChart(curve, container) {
    const points = (curve || []).map((c) => Number(c.elo)).filter((n) => Number.isFinite(n));
    if (points.length < 2) {
      container.innerHTML = `<div class="empty-state" style="padding:18px 0;">Недостаточно партий, чтобы построить график.</div>`;
      return;
    }

    const w = Math.max(260, Math.round(container.clientWidth || 580));
    const h = 110;
    const padX = 10;
    const padY = 12;
    const minVal = Math.min(960, ...points) - 10;
    const maxVal = Math.max(1040, ...points) + 10;
    const span = Math.max(1, maxVal - minVal);
    const xOf = (i) => padX + (i / (points.length - 1)) * (w - padX * 2);
    const yOf = (v) => h - padY - ((v - minVal) / span) * (h - padY * 2);

    const coords = points.map((v, i) => `${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
    const yBase = yOf(1000).toFixed(1);
    const lastX = xOf(points.length - 1).toFixed(1);
    const lastY = yOf(points[points.length - 1]).toFixed(1);

    // Notice: viewBox width matches actual pixel width so text/stroke NEVER stretch!
    container.innerHTML = `
      <div class="chart-meta">
        <span>Старт: ${points[0]}</span>
        <span>Пунктир: 1000</span>
        <span>Сейчас: ${points[points.length - 1]}</span>
      </div>
      <div class="chart-svg-wrap">
        <svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="Динамика рейтинга от ${points[0]} до ${points[points.length - 1]}">
          <line x1="${padX}" y1="${yBase}" x2="${w - padX}" y2="${yBase}" stroke="var(--border-strong)" stroke-dasharray="4 4" stroke-width="1"/>
          <polyline points="${coords}" fill="none" stroke="var(--accent)" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>
          <circle cx="${lastX}" cy="${lastY}" r="4" fill="var(--accent)" stroke="var(--surface)" stroke-width="2"/>
        </svg>
      </div>
    `;
  }

  // --- Player Profile Modal (A11y + Focus Return + Single Scroll) ---
  function openPlayerModal(playerId, triggerEl) {
    const p = (app.state.leaderboard || []).find((x) => x.id === playerId);
    if (!p) return;

    app.lastFocusedEl = triggerEl || document.activeElement;
    const modal = document.getElementById("player-modal");
    const panel = modal.querySelector(".modal-panel");
    const body = document.getElementById("modal-body");

    const isAct = p.is_active !== undefined ? Boolean(p.is_active) : (p.season_games > 0 || p.season_tournaments > 0);
    let progressHtml = "";
    if (p.next_tier_min) {
      const pct = Math.max(0, Math.min(100, ((p.rating - p.tier_min) / (p.next_tier_min - p.tier_min)) * 100));
      progressHtml = `
        <div class="tier-progress">
          <div class="tier-progress-labels">
            <span>${escapeHtml(p.rank_tier)} (${p.tier_min})</span>
            <span>До звания «${escapeHtml(p.next_tier_title)}»: ${Math.max(0, p.next_tier_min - p.rating)}</span>
          </div>
          <div class="progress-track"><div class="progress-fill" style="width:${pct.toFixed(1)}%"></div></div>
        </div>
      `;
    } else {
      progressHtml = `
        <div class="tier-progress">
          <div class="tier-progress-labels">
            <span>${escapeHtml(p.rank_tier)}</span>
            <span class="accent-gold">Высшее звание клуба</span>
          </div>
          <div class="progress-track"><div class="progress-fill" style="width:100%;background:var(--gold-bar)"></div></div>
        </div>
      `;
    }

    const medalsHtml = (p.eternal_medals || []).length
      ? `<div class="medals-row">
          ${p.eternal_medals
            .map((m) => `<div class="medal-item"><strong>${m.rank} место</strong> · ${escapeHtml(m.season_name)} <span class="mono muted">(${m.final_elo})</span></div>`)
            .join("")}
        </div>`
      : `<p class="muted" style="margin:0;font-size:13.5px;">Медали появятся здесь по итогам завершённых сезонов.</p>`;

    const unlocked = new Set((p.achievements || []).map((a) => a.id));
    const allAchs = app.state.rules?.achievements || [];
    const achsHtml = `
      <div class="ach-modal-grid">
        ${allAchs
          .map((a) => {
            const has = unlocked.has(a.id);
            return `
              <div class="ach-modal-item ${has ? "" : "is-locked"}">
                <span class="ach-icon-box" style="width:32px;height:32px;">${achIcon(a.icon)}</span>
                <div>
                  <strong>${escapeHtml(a.title)}</strong>
                  <small>${escapeHtml(a.description)}</small>
                </div>
              </div>
            `;
          })
          .join("")}
      </div>
    `;

    const historyRows = (p.recent_matches || [])
      .map((m) => {
        if (m.entry_type === "bonus") {
          return `
            <div class="history-row history-row--bonus">
              <div class="history-left">
                <span class="res-badge res-badge--bonus">Бонус</span>
                <div class="history-info">
                  <div class="history-title">${escapeHtml(m.round_name)}</div>
                  <div class="history-sub">${escapeHtml(m.tournament_name)}</div>
                </div>
              </div>
              <div class="history-right">
                <span class="delta delta--up">+${m.total_delta}</span>
                <span class="history-after">${m.elo_after}</span>
              </div>
            </div>
          `;
        }
        if (m.entry_type === "forfeit") {
          return `
            <div class="history-row history-row--forfeit">
              <div class="history-left">
                <span class="res-badge res-badge--tp">Тех.</span>
                <div class="history-info">
                  <div class="history-title">с ${escapeHtml(m.opponent)}</div>
                  <div class="history-sub">${escapeHtml(m.tournament_name)} · не идёт в зачёт</div>
                </div>
              </div>
              <div class="history-right">
                <span class="delta delta--flat">0</span>
                <span class="history-after">${m.elo_after}</span>
              </div>
            </div>
          `;
        }
        const sideCls = m.color === "white" ? "side-dot--white" : "side-dot--black";
        const sideText = m.color === "white" ? "Белые" : "Чёрные";
        const resMap = { W: ["win", "В"], L: ["loss", "П"], D: ["draw", "Н"] };
        const [resCls, resText] = resMap[m.result] || ["draw", "Н"];
        const bountyText = m.bounty > 0 ? `<span class="accent-gold">+${m.bounty} за победу над ТОП-3</span>` : "";
        return `
          <div class="history-row">
            <div class="history-left">
              <span class="res-badge res-badge--${resCls}">${resText}</span>
              <div class="history-info">
                <div class="history-title">
                  <span class="side-dot ${sideCls}" title="${sideText}"></span>${escapeHtml(m.opponent)}
                  <span class="mono muted" style="font-weight:400;">(${m.opponent_elo})</span>
                </div>
                <div class="history-sub">
                  <span>${escapeHtml(m.tournament_name)} · ${escapeHtml(m.round_name)}</span>
                  <span>K = ${m.k_factor}</span>
                  ${bountyText}
                </div>
              </div>
            </div>
            <div class="history-right">
              ${formatDelta(m.total_delta)}
              <span class="history-after">${m.elo_after}</span>
            </div>
          </div>
        `;
      })
      .join("");

    const placeBadge = isAct && p.rank <= 3
      ? `<span class="place-badge place-badge--${p.rank}">${ICONS.crown} ${p.rank} место</span>`
      : isAct
        ? `<span class="soft-tag">${p.rank} место</span>`
        : `<span class="soft-tag">без рейтинга</span>`;

    const calBadge = p.is_calibrating
      ? `<span class="soft-tag">калибровка: ${p.season_games} из 10</span>`
      : "";

    body.innerHTML = `
      <div class="profile-head">
        <div class="profile-avatar" aria-hidden="true">${escapeHtml(initials(p.nickname))}</div>
        <div class="profile-info">
          <h2 id="modal-player-name">${escapeHtml(p.nickname)}</h2>
          <div class="profile-badges">
            ${placeBadge}
            ${renderTierPill(p.rank_tier, p.rank_id)}
            ${calBadge}
          </div>
        </div>
        <div class="profile-elo-block">
          <div class="profile-elo">${p.rating}</div>
          <div class="muted" style="font-size:12.5px;">За турнир: ${formatDelta(p.last_tournament_delta)}</div>
        </div>
      </div>

      ${progressHtml}

      <div class="profile-stats-grid">
        <div class="pstat">
          <span class="pstat-label">Пик за всё время</span>
          <strong class="accent-gold">${p.all_time_peak}</strong>
          <small>Побед в турнирах: ${p.titles_won}</small>
        </div>
        <div class="pstat">
          <span class="pstat-label">В–Н–П в сезоне</span>
          <strong>${p.season_wins}–${p.season_draws}–${p.season_losses}</strong>
          <small>Всего: ${p.total_wins}–${p.total_draws}–${p.total_losses}</small>
        </div>
        <div class="pstat">
          <span class="pstat-label">Доля побед</span>
          <strong>${p.season_winrate}%</strong>
          <small>Всего: ${p.total_winrate}%</small>
        </div>
        <div class="pstat">
          <span class="pstat-label">Победы над ТОП-3</span>
          <strong>${p.season_scalps}</strong>
          <small>Всего: ${p.total_scalps}</small>
        </div>
        <div class="pstat">
          <span class="pstat-label">Серия побед</span>
          <strong>${p.win_streak}</strong>
          <small>Лучшая: ${p.best_win_streak}</small>
        </div>
        <div class="pstat">
          <span class="pstat-label">Турниры</span>
          <strong>${p.season_tournaments}</strong>
          <small>Всего: ${p.total_tournaments}</small>
        </div>
      </div>

      <div class="modal-section">
        <h3>Динамика рейтинга</h3>
        <div class="chart-box" id="modal-chart-box"></div>
      </div>

      <div class="modal-section">
        <h3>Медали сезонов</h3>
        ${medalsHtml}
      </div>

      <div class="modal-section">
        <h3>Достижения (${unlocked.size} из ${allAchs.length})</h3>
        ${achsHtml}
      </div>

      <div class="modal-section">
        <h3>Последние партии</h3>
        <div class="history-legend">
          <span><strong>В</strong> — победа</span>
          <span><strong>Н</strong> — ничья</span>
          <span><strong>П</strong> — поражение</span>
          <span><strong>Бонус</strong> — за место в турнире</span>
          <span><strong>Тех.</strong> — не в зачёт</span>
        </div>
        <div class="history-list">
          ${historyRows || `<div class="muted" style="font-size:13.5px;">Зачётных партий пока нет.</div>`}
        </div>
      </div>
    `;

    modal.hidden = false;
    document.body.style.overflow = "hidden";
    panel.scrollTop = 0;

    // Measure chart box AFTER modal is visible so SVG text/stroke scale cleanly 1:1
    const chartBox = document.getElementById("modal-chart-box");
    renderRatingChart(p.rating_curve, chartBox);

    panel.focus();
    if (app.tg && app.tg.BackButton) app.tg.BackButton.show();
  }

  function closeModal() {
    const modal = document.getElementById("player-modal");
    if (modal.hidden) return;
    modal.hidden = true;
    document.body.style.overflow = "";
    if (app.tg && app.tg.BackButton) app.tg.BackButton.hide();
    if (app.lastFocusedEl && typeof app.lastFocusedEl.focus === "function") {
      app.lastFocusedEl.focus();
      app.lastFocusedEl = null;
    }
  }

  // --- Reliable Hash Router ---
  function normalizeTab(raw) {
    const cleaned = String(raw || "").replace(/^#/, "").trim().toLowerCase();
    return VALID_TABS.has(cleaned) ? cleaned : "leaderboard";
  }

  function switchTab(rawTab, { updateHash = true } = {}) {
    const tabId = normalizeTab(rawTab);
    app.activeTab = tabId;

    document.querySelectorAll(".nav-link[data-tab]").forEach((btn) => {
      const active = btn.dataset.tab === tabId;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });

    document.querySelectorAll(".tab-panel").forEach((panel) => {
      const active = panel.id === `tab-${tabId}`;
      panel.classList.toggle("is-active", active);
      panel.hidden = !active;
    });

    if (updateHash && location.hash !== `#${tabId}`) {
      history.replaceState(null, "", `#${tabId}`);
    }
  }

  // --- Events ---
  function bindEvents() {
    document.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    document.querySelectorAll("[data-tab-link]").forEach((link) => {
      link.addEventListener("click", (e) => {
        e.preventDefault();
        switchTab(link.dataset.tabLink);
      });
    });

    window.addEventListener("hashchange", () => {
      const normalized = normalizeTab(location.hash);
      if (location.hash !== `#${normalized}`) {
        history.replaceState(null, "", `#${normalized}`);
      }
      switchTab(normalized, { updateHash: false });
    });

    document.getElementById("search-input").addEventListener("input", (e) => {
      app.searchQuery = e.target.value;
      renderLeaderboard();
    });

    document.getElementById("tier-filters").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-tier]");
      if (!btn) return;
      app.tierFilter = btn.dataset.tier;
      renderTierFilters();
      renderLeaderboard();
    });

    document.querySelector("#lb-table thead").addEventListener("click", (e) => {
      const btn = e.target.closest(".sort-btn[data-sort]");
      if (!btn) return;
      const key = btn.dataset.sort;
      if (app.sortKey === key) {
        app.sortDir = app.sortDir === "asc" ? "desc" : "asc";
      } else {
        app.sortKey = key;
        app.sortDir = key === "rank" || key === "nickname" ? "asc" : "desc";
      }
      renderLeaderboard();
    });

    // Event delegation for podium, desktop table buttons, mobile cards, and unranked list
    document.getElementById("tab-leaderboard").addEventListener("click", (e) => {
      const trigger = e.target.closest("[data-player-id]");
      if (trigger) openPlayerModal(trigger.dataset.playerId, trigger);
    });

    document.querySelectorAll("[data-close-modal]").forEach((el) => {
      el.addEventListener("click", closeModal);
    });

    // Focus trap inside modal + Escape close
    document.addEventListener("keydown", (e) => {
      const modal = document.getElementById("player-modal");
      if (modal.hidden) return;
      if (e.key === "Escape") {
        closeModal();
        return;
      }
      if (e.key === "Tab") {
        const focusable = modal.querySelectorAll(
          'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), [tabindex="0"]'
        );
        if (!focusable.length) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    });

    ["calc-ra", "calc-rb", "calc-k", "calc-s", "calc-bounty"].forEach((id) => {
      document.getElementById(id).addEventListener("input", updateCalculator);
      document.getElementById(id).addEventListener("change", updateCalculator);
    });
  }

  async function init() {
    initTelegramWebApp();
    initTheme();
    bindEvents();
    updateCalculator();

    // Normalize initial hash immediately (handles #nonexistent safely)
    const initialTab = normalizeTab(location.hash);
    if (location.hash && location.hash !== `#${initialTab}`) {
      history.replaceState(null, "", `#${initialTab}`);
    }
    switchTab(initialTab, { updateHash: false });

    try {
      const resp = await fetch(`${STATE_URL}?v=${Date.now()}`, { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      app.state = await resp.json();
      renderHeader();
      renderPodium();
      renderTierFilters();
      renderLeaderboard();
      renderHallOfFame();
      renderRulesGuides();
    } catch (err) {
      const banner = document.getElementById("status-banner");
      banner.hidden = false;
      banner.textContent = `Не удалось загрузить данные рейтинга (${err.message}). Попробуйте обновить страницу чуть позже.`;
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

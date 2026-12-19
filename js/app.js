(() => {
  "use strict";

  const STATE_URL = "data/elo_state.json";

  const app = {
    state: null,
    sortKey: "rank",
    sortDir: "asc",
    searchQuery: "",
    tierFilter: "all",
    countdownTimer: null,
    tg: null,
  };

  // --- SVG Marks (flat, crisp 2015-2020 style) ---
  function crownSvg(rank) {
    const color = rank === 1 ? "#e5b800" : rank === 2 ? "#a7b3bf" : "#cc7a38";
    return `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true" style="color:${color}"><path fill="currentColor" d="M3 18h18v2H3v-2zm0-2L2 7l5.5 4L12 5l4.5 6L22 7l-1 9H3z"/></svg>`;
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function initials(nick) {
    const clean = String(nick || "?").replace(/[^a-zA-Zа-яА-ЯёЁ0-9]/g, "");
    if (clean.length >= 2) return clean.slice(0, 2).toUpperCase();
    return (nick || "?").slice(0, 2).toUpperCase();
  }

  function formatDelta(val) {
    const n = Number(val || 0);
    if (n > 0) return `<span class="delta delta--up">▲ +${n}</span>`;
    if (n < 0) return `<span class="delta delta--down">▼ ${n}</span>`;
    return `<span class="delta delta--flat">0</span>`;
  }

  function formatDate(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return String(iso);
      return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric" });
    } catch {
      return String(iso);
    }
  }

  function renderTierTag(title, color) {
    const c = color || "#8b98a5";
    return `<span class="tier-tag" style="color:${escapeHtml(c)}">${escapeHtml(title)}</span>`;
  }

  // --- Telegram Mini App ---
  function initTelegramWebApp() {
    const tg = window.Telegram && window.Telegram.WebApp;
    if (!tg) return;
    app.tg = tg;
    try {
      tg.ready();
      tg.expand();
      if (typeof tg.setHeaderColor === "function") tg.setHeaderColor("#0a0d10");
      if (typeof tg.setBackgroundColor === "function") tg.setBackgroundColor("#0f1215");
      if (tg.BackButton) tg.BackButton.onClick(() => closeModal());
    } catch {
      // Outside Telegram WebView
    }
  }

  // --- Countdown ---
  function startCountdown(endIso) {
    if (app.countdownTimer) clearInterval(app.countdownTimer);
    const els = {
      d: document.getElementById("cd-days"),
      h: document.getElementById("cd-hours"),
      m: document.getElementById("cd-mins"),
      s: document.getElementById("cd-secs"),
    };
    const target = endIso ? new Date(endIso).getTime() : NaN;

    const tick = () => {
      if (Number.isNaN(target)) {
        els.d.textContent = els.h.textContent = els.m.textContent = els.s.textContent = "--";
        return;
      }
      const diff = Math.max(0, target - Date.now());
      els.d.textContent = String(Math.floor(diff / 86400000)).padStart(2, "0");
      els.h.textContent = String(Math.floor((diff % 86400000) / 3600000)).padStart(2, "0");
      els.m.textContent = String(Math.floor((diff % 3600000) / 60000)).padStart(2, "0");
      els.s.textContent = String(Math.floor((diff % 60000) / 1000)).padStart(2, "0");
    };

    tick();
    app.countdownTimer = setInterval(tick, 1000);
  }

  // --- Header & KPIs ---
  function renderHeader() {
    const s = app.state;
    const season = s.current_season || {};
    document.getElementById("season-name").textContent = season.name || "Сезон #1";
    document.getElementById("club-subtitle").textContent =
      (s.club && s.club.subtitle) || "Рейтинг клуба OCTOCHESS";

    const tgLink = document.getElementById("tg-link");
    if (s.club && s.club.telegram) tgLink.href = s.club.telegram;

    document.getElementById("demo-badge").hidden = !s.is_demo;
    document.getElementById("stat-players").textContent = s.stats?.total_players ?? 0;
    document.getElementById("stat-matches").textContent = s.stats?.total_rated_matches ?? 0;
    document.getElementById("stat-tournaments").textContent = season.tournaments_count ?? 0;
    document.getElementById("stat-avg-elo").textContent = s.stats?.average_elo ?? 1000;
    document.getElementById("last-tournament-label").textContent = season.last_tournament_name || "Нет завершённых турниров";
    document.getElementById("updated-at").textContent = `Обновлено: ${formatDate(s.generated_at)}`;
    startCountdown(season.end_date);
  }

  // --- TOP-3 Podium ---
  function renderPodium() {
    const grid = document.getElementById("podium-grid");
    const top3 = (app.state.leaderboard || []).slice(0, 3);
    if (!top3.length) {
      grid.innerHTML = `<div class="panel empty-msg" style="grid-column:1/-1;">Пока нет сыгранных партий.</div>`;
      return;
    }

    grid.innerHTML = top3
      .map((p) => {
        const pos = p.rank;
        return `
          <article class="podium-card podium-card--${pos}" data-player-id="${escapeHtml(p.id)}" tabindex="0" role="button" title="${escapeHtml(p.nickname)}">
            <div class="podium-top">
              <span class="crown-tag crown-tag--${pos}">${crownSvg(pos)} #${pos}</span>
              ${renderTierTag(p.rank_tier, p.rank_color)}
            </div>
            <div class="podium-body">
              <div class="avatar-sq">${escapeHtml(initials(p.nickname))}</div>
              <div class="podium-identity">
                <div class="podium-nick">${escapeHtml(p.nickname)}</div>
                <div class="mono muted" style="font-size:11.5px;">Пик: ${p.all_time_peak} · Игр: ${p.season_games}</div>
              </div>
            </div>
            <div class="podium-elo-line">
              <span class="podium-elo">${p.rating}</span>
              ${formatDelta(p.last_tournament_delta)}
            </div>
            <div class="podium-stats">
              <span>${p.season_wins}-${p.season_draws}-${p.season_losses}</span>
              <span>WR ${p.season_winrate}%</span>
              <span>СКАЛЬПЫ: ${p.season_scalps}</span>
            </div>
          </article>
        `;
      })
      .join("");
  }

  // --- Tier Filters ---
  function renderTierFilters() {
    const wrap = document.getElementById("tier-filters");
    const tiers = app.state.rules?.rank_tiers || [];
    const pills = [
      { id: "all", label: "Все" },
      ...tiers.map((t) => ({ id: t.id, label: t.title })),
    ];
    wrap.innerHTML = pills
      .map(
        (item) =>
          `<button type="button" class="filter-btn ${app.tierFilter === item.id ? "is-active" : ""}" data-tier="${escapeHtml(item.id)}">${escapeHtml(item.label)}</button>`
      )
      .join("");
  }

  // --- Leaderboard Table ---
  function getFilteredSortedPlayers() {
    const q = app.searchQuery.trim().toLowerCase();
    const list = (app.state.leaderboard || []).filter((p) => {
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

  function renderLeaderboard() {
    const tbody = document.getElementById("lb-tbody");
    const empty = document.getElementById("lb-empty");
    const rows = getFilteredSortedPlayers();

    document.querySelectorAll("#lb-table thead th[data-sort]").forEach((th) => {
      th.classList.remove("is-sorted-asc", "is-sorted-desc");
      if (th.dataset.sort === app.sortKey) {
        th.classList.add(app.sortDir === "asc" ? "is-sorted-asc" : "is-sorted-desc");
      }
    });

    if (!rows.length) {
      tbody.innerHTML = "";
      empty.hidden = false;
      return;
    }
    empty.hidden = true;

    tbody.innerHTML = rows
      .map((p) => {
        const crown = p.rank <= 3 && p.season_games > 0 ? crownSvg(p.rank) : "";
        const rankCls = p.rank <= 3 ? `rank-pos--${p.rank}` : "";
        const kTag = p.is_calibrating ? `<span class="row-flag" title="Калибровка (K=40)">K40</span>` : "";
        const stTag = p.win_streak >= 3 ? `<span class="row-flag row-flag--streak" title="Серия побед">W${p.win_streak}</span>` : "";
        return `
          <tr data-player-id="${escapeHtml(p.id)}" tabindex="0" role="button" title="Открыть профиль ${escapeHtml(p.nickname)}">
            <td class="td-center"><span class="rank-pos ${rankCls}">${crown}${p.rank}</span></td>
            <td>
              <div class="player-cell">
                <div class="avatar-xs">${escapeHtml(initials(p.nickname))}</div>
                <span class="player-nick" title="${escapeHtml(p.nickname)}">${escapeHtml(p.nickname)}</span>
                ${kTag}${stTag}
              </div>
            </td>
            <td class="td-right"><span class="elo-val">${p.rating}</span></td>
            <td class="td-right">${formatDelta(p.last_tournament_delta)}</td>
            <td>${renderTierTag(p.rank_tier, p.rank_color)}</td>
            <td class="td-center mono">${p.season_wins}-${p.season_draws}-${p.season_losses}</td>
            <td class="td-right mono">${p.season_winrate}%</td>
            <td class="td-center mono">${p.season_scalps > 0 ? p.season_scalps : "—"}</td>
            <td class="td-right mono muted">${p.all_time_peak}</td>
          </tr>
        `;
      })
      .join("");
  }

  // --- Hall of Fame ---
  function renderHallOfFame() {
    const rec = app.state.records || {};
    const items = [
      { label: "Пик рейтинга", data: rec.highest_peak },
      { label: "Скальпы ТОП-3", data: rec.most_scalps },
      { label: "Серия побед", data: rec.longest_streak },
      { label: "Турниров сыграно", data: rec.most_tournaments },
    ];
    document.getElementById("records-grid").innerHTML = items
      .map(
        (item) => `
        <div class="record-box">
          <div class="record-title">${item.label}</div>
          <div class="record-num">${item.data ? item.data.value : "—"}</div>
          <div class="record-player" title="${item.data ? escapeHtml(item.data.nickname) : ""}">${item.data ? escapeHtml(item.data.nickname) : "Нет данных"}</div>
        </div>
      `
      )
      .join("");

    const seasons = app.state.seasons_history || [];
    const hofList = document.getElementById("hof-list");
    if (!seasons.length) {
      hofList.innerHTML = `<div class="panel empty-msg">Первый сезон ещё идёт. Итоги появятся здесь после его закрытия.</div>`;
      return;
    }

    hofList.innerHTML = seasons
      .map(
        (s) => `
        <div class="hof-box">
          <div class="hof-box-head">
            <h3>${escapeHtml(s.name)}</h3>
            <span class="mono muted" style="font-size:12px;">${formatDate(s.start_date)} — ${formatDate(s.end_date)} · ${s.participants_count} игр. · ${s.games_count} партий</span>
          </div>
          <div class="hof-grid">
            ${(s.top3 || [])
              .map(
                (w) => `
                <div class="hof-cell">
                  <div class="hof-cell-top">
                    <span class="crown-tag crown-tag--${w.rank}">${crownSvg(w.rank)} #${w.rank} · ${escapeHtml(w.medal)}</span>
                    <span>${w.final_elo} ELO</span>
                  </div>
                  <div class="hof-cell-name">${escapeHtml(w.nickname)}</div>
                  <div class="hof-cell-sub">${w.wins}-${w.draws}-${w.losses} · WR ${w.winrate}% · Скальпы: ${w.scalps}</div>
                </div>
              `
              )
              .join("")}
          </div>
        </div>
      `
      )
      .join("");
  }

  // --- Rules Guides & Calculator ---
  function renderRulesGuides() {
    const tiers = app.state.rules?.rank_tiers || [];
    document.getElementById("tiers-grid").innerHTML = tiers
      .slice()
      .reverse()
      .map((t) => {
        const range = t.max === null ? `${t.min}+` : t.min === 0 ? `< ${t.max + 1}` : `${t.min}–${t.max}`;
        return `
          <div class="tier-box" style="border-top-color:${escapeHtml(t.color)}">
            <strong style="color:${escapeHtml(t.color)}">${escapeHtml(t.title)}</strong>
            <span>${range} ELO</span>
          </div>
        `;
      })
      .join("");

    const achs = app.state.rules?.achievements || [];
    document.getElementById("ach-guide-grid").innerHTML = achs
      .map(
        (a) => `
        <div class="ach-ref">
          <span class="ach-ref-code">${escapeHtml(a.id)}</span>
          <strong>${escapeHtml(a.title)}</strong>
          <span>${escapeHtml(a.description)}</span>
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
    deltaEl.textContent = `${totalDelta > 0 ? "+" : ""}${totalDelta}${bounty ? " (+10)" : ""}`;
    deltaEl.className = totalDelta > 0 ? "gain" : totalDelta < 0 ? "loss" : "delta--flat";
    document.getElementById("calc-new").textContent = String(newRating);
  }

  // --- SVG Sparkline (flat broadcast chart) ---
  function buildSparklineSvg(curve) {
    const points = (curve || []).map((c) => Number(c.elo)).filter((n) => Number.isFinite(n));
    if (points.length < 2) {
      return `<div class="muted" style="text-align:center;padding:18px 0;font-size:12px;">Недостаточно партий для графика</div>`;
    }
    const w = 640;
    const h = 90;
    const padLeft = 40;
    const padRight = 12;
    const padY = 12;
    const minVal = Math.min(960, ...points) - 10;
    const maxVal = Math.max(1040, ...points) + 10;
    const span = Math.max(1, maxVal - minVal);
    const xOf = (i) => padLeft + (i / (points.length - 1)) * (w - padLeft - padRight);
    const yOf = (v) => h - padY - ((v - minVal) / span) * (h - padY * 2);
    const poly = points.map((v, i) => `${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
    const yBase = yOf(1000).toFixed(1);
    const lastX = xOf(points.length - 1).toFixed(1);
    const lastY = yOf(points[points.length - 1]).toFixed(1);

    return `
      <svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="График ELO">
        <line x1="${padLeft}" y1="${yBase}" x2="${w - padRight}" y2="${yBase}" stroke="#445261" stroke-dasharray="4 3" stroke-width="1"/>
        <text x="4" y="${Number(yBase) + 3}" fill="#6f7c89" font-size="10" font-family="Roboto Mono, monospace">1000</text>
        <polyline points="${poly}" fill="none" stroke="#00b39f" stroke-width="2" stroke-linejoin="round"/>
        <circle cx="${lastX}" cy="${lastY}" r="3.5" fill="#00b39f" stroke="#11151a" stroke-width="1.5"/>
      </svg>
    `;
  }

  // --- Profile Modal ---
  function openPlayerModal(playerId) {
    const p = (app.state.leaderboard || []).find((x) => x.id === playerId);
    if (!p) return;

    const modal = document.getElementById("player-modal");
    const body = document.getElementById("modal-body");

    let progressHtml = "";
    if (p.next_tier_min) {
      const pct = Math.max(0, Math.min(100, ((p.rating - p.tier_min) / (p.next_tier_min - p.tier_min)) * 100));
      progressHtml = `
        <div class="tier-bar">
          <div class="tier-bar-labels">
            <span>${escapeHtml(p.rank_tier)} (${p.tier_min})</span>
            <span>До «${escapeHtml(p.next_tier_title)}»: ${Math.max(0, p.next_tier_min - p.rating)} ELO</span>
          </div>
          <div class="bar-track"><div class="bar-fill" style="width:${pct.toFixed(1)}%"></div></div>
        </div>
      `;
    } else {
      progressHtml = `
        <div class="tier-bar">
          <div class="tier-bar-labels">
            <span>${escapeHtml(p.rank_tier)}</span>
            <span style="color:var(--gold)">Максимальное звание</span>
          </div>
          <div class="bar-track"><div class="bar-fill" style="width:100%;background:var(--gold)"></div></div>
        </div>
      `;
    }

    const medalsHtml = (p.eternal_medals || []).length
      ? `<div class="medal-list">
          ${p.eternal_medals
            .map(
              (m) =>
                `<div class="medal-box"><strong>#${m.rank} ${escapeHtml(m.medal)}</strong> · ${escapeHtml(m.season_name)} <span class="mono muted">(${m.final_elo})</span></div>`
            )
            .join("")}
        </div>`
      : `<div class="muted" style="font-size:12px;">Вечных медалей пока нет.</div>`;

    const unlocked = new Set((p.achievements || []).map((a) => a.id));
    const allAchs = app.state.rules?.achievements || [];
    const achsHtml = `
      <div class="ach-list">
        ${allAchs
          .map(
            (a) => `
            <div class="ach-item ${unlocked.has(a.id) ? "" : "is-locked"}">
              <strong>${escapeHtml(a.title)}</strong>
              <small>${escapeHtml(a.description)}</small>
            </div>
          `
          )
          .join("")}
      </div>
    `;

    const rowsHtml = (p.recent_matches || [])
      .map((m) => {
        if (m.entry_type === "bonus") {
          return `
            <tr class="hist-row--bonus">
              <td><span class="res-box res-B">B</span></td>
              <td><strong>${escapeHtml(m.round_name)}</strong><div class="muted" style="font-size:11px;">${escapeHtml(m.tournament_name)}</div></td>
              <td class="td-center mono muted">—</td>
              <td class="td-right"><span class="delta delta--up">+${m.total_delta}</span></td>
              <td class="td-right mono">${m.elo_after}</td>
            </tr>
          `;
        }
        if (m.entry_type === "forfeit") {
          return `
            <tr class="hist-row--forfeit">
              <td><span class="res-box res-T">ТП</span></td>
              <td>vs ${escapeHtml(m.opponent)}<div class="muted" style="font-size:11px;">${escapeHtml(m.note || "Не в зачёт")}</div></td>
              <td class="td-center mono muted">—</td>
              <td class="td-right"><span class="delta delta--flat">0</span></td>
              <td class="td-right mono">${m.elo_after}</td>
            </tr>
          `;
        }
        const sideCls = m.color === "white" ? "side-w" : "side-b";
        const r = m.result === "W" ? "W" : m.result === "L" ? "L" : "D";
        const dCls = m.total_delta > 0 ? "delta--up" : m.total_delta < 0 ? "delta--down" : "delta--flat";
        const dSign = m.total_delta > 0 ? "+" : "";
        const bTag = m.bounty > 0 ? `<span class="inline-tag inline-tag--gold">+${m.bounty} БАУНТИ</span>` : "";
        const tags = (m.tags || []).map((t) => `<span class="inline-tag">${escapeHtml(t)}</span>`).join("");
        return `
          <tr>
            <td><span class="res-box res-${r}">${r}</span></td>
            <td>
              <span class="side-dot ${sideCls}" title="${m.color === "white" ? "Белые" : "Чёрные"}"></span>
              <strong>${escapeHtml(m.opponent)}</strong> <span class="mono muted">(${m.opponent_elo})</span>${bTag}${tags}
              <div class="muted" style="font-size:11px;">${escapeHtml(m.tournament_name)} · ${escapeHtml(m.round_name)}</div>
            </td>
            <td class="td-center mono muted">K${m.k_factor}</td>
            <td class="td-right"><span class="delta ${dCls}">${dSign}${m.total_delta}</span></td>
            <td class="td-right mono">${m.elo_after}</td>
          </tr>
        `;
      })
      .join("");

    const kTag = p.is_calibrating
      ? `<span class="row-flag">КАЛИБРОВКА K=40 (${p.season_games}/10)</span>`
      : `<span class="row-flag">K=24 / 32</span>`;
    const crownTag = p.rank <= 3 && p.season_games > 0 ? `<span class="crown-tag crown-tag--${p.rank}">${crownSvg(p.rank)} #${p.rank}</span>` : "";

    body.innerHTML = `
      <div class="prof-head">
        <div class="prof-avatar">${escapeHtml(initials(p.nickname))}</div>
        <div class="prof-main">
          <h2 id="modal-player-name">${escapeHtml(p.nickname)}</h2>
          <div class="prof-tags">
            ${crownTag}
            ${renderTierTag(p.rank_tier, p.rank_color)}
            ${kTag}
          </div>
        </div>
        <div class="prof-elo-wrap">
          <div class="prof-elo">${p.rating}</div>
          <div>${formatDelta(p.last_tournament_delta)}</div>
        </div>
      </div>

      ${progressHtml}

      <div class="prof-stats">
        <div class="pstat"><span>Пик ELO</span><strong style="color:var(--gold)">${p.all_time_peak}</strong><small>Титулов: ${p.titles_won}</small></div>
        <div class="pstat"><span>В-Н-П (сезон)</span><strong>${p.season_wins}-${p.season_draws}-${p.season_losses}</strong><small>Всего: ${p.total_wins}-${p.total_draws}-${p.total_losses}</small></div>
        <div class="pstat"><span>Винрейт</span><strong>${p.season_winrate}%</strong><small>Всего: ${p.total_winrate}%</small></div>
        <div class="pstat"><span>Скальпы ТОП-3</span><strong>${p.season_scalps}</strong><small>Всего: ${p.total_scalps}</small></div>
        <div class="pstat"><span>Серия побед</span><strong>${p.win_streak}</strong><small>Лучшая: ${p.best_win_streak}</small></div>
        <div class="pstat"><span>Турниров</span><strong>${p.season_tournaments}</strong><small>Всего: ${p.total_tournaments}</small></div>
      </div>

      <div class="m-section">
        <h3>График ELO</h3>
        <div class="spark-wrap">${buildSparklineSvg(p.rating_curve)}</div>
      </div>

      <div class="m-section">
        <h3>Вечные медали сезонов</h3>
        ${medalsHtml}
      </div>

      <div class="m-section">
        <h3>Ачивки (${unlocked.size}/${allAchs.length})</h3>
        ${achsHtml}
      </div>

      <div class="m-section">
        <h3>Последние матчи</h3>
        <div class="table-scroll">
          <table class="hist-table">
            <thead>
              <tr>
                <th style="width:40px;">Итог</th>
                <th>Соперник / событие</th>
                <th class="th-center" style="width:48px;">K</th>
                <th class="th-right" style="width:66px;">Δ</th>
                <th class="th-right" style="width:60px;">ELO</th>
              </tr>
            </thead>
            <tbody>${rowsHtml || `<tr><td colspan="5" class="muted">Нет записей</td></tr>`}</tbody>
          </table>
        </div>
      </div>
    `;

    modal.hidden = false;
    document.body.style.overflow = "hidden";
    if (app.tg && app.tg.BackButton) app.tg.BackButton.show();
  }

  function closeModal() {
    const modal = document.getElementById("player-modal");
    if (modal.hidden) return;
    modal.hidden = true;
    document.body.style.overflow = "";
    if (app.tg && app.tg.BackButton) app.tg.BackButton.hide();
  }

  // --- Tabs ---
  function switchTab(tabId) {
    const valid = ["leaderboard", "hall", "rules"].includes(tabId) ? tabId : "leaderboard";
    document.querySelectorAll(".topnav-tab").forEach((btn) => {
      const active = btn.dataset.tab === valid;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      const active = panel.id === `tab-${valid}`;
      panel.classList.toggle("is-active", active);
      panel.hidden = !active;
    });
    if (location.hash !== `#${valid}`) history.replaceState(null, "", `#${valid}`);
  }

  // --- Events ---
  function bindEvents() {
    document.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    document.querySelectorAll("[data-tab-link]").forEach((a) => {
      a.addEventListener("click", (e) => {
        e.preventDefault();
        switchTab(a.dataset.tabLink);
      });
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
      const th = e.target.closest("th[data-sort]");
      if (!th) return;
      const key = th.dataset.sort;
      if (app.sortKey === key) {
        app.sortDir = app.sortDir === "asc" ? "desc" : "asc";
      } else {
        app.sortKey = key;
        app.sortDir = key === "rank" || key === "nickname" ? "asc" : "desc";
      }
      renderLeaderboard();
    });

    const openHandler = (e) => {
      const el = e.target.closest("[data-player-id]");
      if (el) openPlayerModal(el.dataset.playerId);
    };
    const keyHandler = (e) => {
      if (e.key === "Enter" || e.key === " ") {
        const el = e.target.closest("[data-player-id]");
        if (el) {
          e.preventDefault();
          openPlayerModal(el.dataset.playerId);
        }
      }
    };

    document.getElementById("podium-grid").addEventListener("click", openHandler);
    document.getElementById("lb-tbody").addEventListener("click", openHandler);
    document.getElementById("podium-grid").addEventListener("keydown", keyHandler);
    document.getElementById("lb-tbody").addEventListener("keydown", keyHandler);

    document.querySelectorAll("[data-close-modal]").forEach((el) => {
      el.addEventListener("click", closeModal);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeModal();
    });

    ["calc-ra", "calc-rb", "calc-k", "calc-s", "calc-bounty"].forEach((id) => {
      document.getElementById(id).addEventListener("input", updateCalculator);
      document.getElementById(id).addEventListener("change", updateCalculator);
    });
  }

  async function init() {
    initTelegramWebApp();
    bindEvents();
    updateCalculator();

    const hash = location.hash.replace("#", "");
    if (["leaderboard", "hall", "rules"].includes(hash)) switchTab(hash);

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
      banner.innerHTML =
        `Не удалось загрузить <code>${STATE_URL}</code> (${escapeHtml(err.message)}). ` +
        `Запустите локальный сервер: <code>python -m http.server 8080</code>.`;
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

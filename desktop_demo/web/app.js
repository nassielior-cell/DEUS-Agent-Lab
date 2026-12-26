// SPDX-License-Identifier: MPL-2.0
(function () {
  "use strict";

  const fixtures = window.DEUS_COMPONENT_FIXTURES || { descriptors: [], source: "missing" };
  const state = {
    route: "home",
    locale: "en",
    scenario: "A",
    theme: "dark",
    motion: "full",
    scale: "100",
    taskState: "WAITING_APPROVAL",
    fixtureStep: 0,
    lastFocus: null
  };

  const NAV = [
    { label: ["Today", "היום"], items: [
      ["home", "⌂", "Home", "בית"], ["conversation", "◌", "Conversation", "שיחה"], ["work", "◫", "Active work", "עבודה פעילה", "1"], ["longwork", "◷", "Long-running", "עבודה ממושכת"]
    ]},
    { label: ["Your space", "המרחב שלך"], items: [
      ["history", "☷", "Chats", "שיחות"], ["memory", "◇", "Memory & data", "זיכרון ונתונים"], ["files", "▱", "Files", "קבצים"]
    ]},
    { label: ["Services", "שירותים"], items: [
      ["connections", "⌘", "Connections", "חיבורים", "3"], ["notifications", "♢", "Notifications", "התראות"], ["remote", "⌁", "Remote access", "גישה מרחוק"]
    ]},
    { label: ["Deus", "דאוס"], items: [
      ["profile", "○", "Profile", "פרופיל"], ["account", "◎", "Account", "חשבון"], ["brain", "✦", "AI brain", "מוח AI"], ["license", "▣", "License / plan", "רישיון / תוכנית"], ["privacy", "◈", "Privacy", "פרטיות"], ["settings", "⚙", "Settings", "הגדרות"], ["admin", "⌗", "Personal Admin", "מנהל אישי"]
    ]}
  ];

  const SCENARIOS = [
    ["A", "Home / Ready", "home"], ["B", "Conversation / Input", "conversation"], ["C", "Active Work", "work"],
    ["D", "Streaming fake component", "conversation"], ["E", "Tool proposal", "conversation"], ["F", "Waiting authorization", "work"],
    ["G", "Executing", "work"], ["H", "Verifying", "work"], ["I", "Verified", "work"], ["J", "Partial", "work"],
    ["K", "Uncertain / Stale", "work"], ["L", "Failed", "errors"], ["M", "Resource degraded", "errors"], ["N", "Offline / local-only", "home"],
    ["O", "No compatible component", "brain"], ["P", "Personal Admin overview", "admin"], ["Q", "Admin resources", "admin"],
    ["R", "Dynamic fake component inventory", "capabilities"], ["S", "Profile", "profile"], ["T", "Account not configured", "account"],
    ["U", "Account verification pending", "account"], ["V", "Account verified simulated", "account"], ["W", "Connection disconnected", "connections"],
    ["X", "Connection reauthentication required", "connections"], ["Y", "Multiple accounts — choose one", "connections"], ["Z", "Waiting authentication", "connections"],
    ["AA", "Waiting 2FA", "connections"], ["AB", "Waiting CAPTCHA", "connections"], ["AC", "AI Brain LOCAL_ONLY", "brain"],
    ["AD", "AI Brain HYBRID_BYOK not configured", "brain"], ["AE", "AI Brain EXTERNAL_FIRST unavailable", "brain"], ["AF", "Notification settings", "notifications"],
    ["AG", "Queued vs delivered", "notifications"], ["AH", "Notification delivery failure", "notifications"], ["AI", "Remote Access / pairing", "remote"],
    ["AJ", "Stale / revoked remote endpoint", "remote"], ["AK", "Long-Running Work overview", "longwork"], ["AL", "BACKGROUND_ECO", "longwork"],
    ["AM", "DEDICATED_AWAY", "longwork"], ["AN", "User-return demotion", "longwork"], ["AO", "Checkpointed task", "longwork"],
    ["AP", "License active simulated", "license"], ["AQ", "Grace period", "license"], ["AR", "Expired / Limited Mode", "license"],
    ["AS", "License server unavailable", "license"], ["AT", "Memory & Data overview", "memory"], ["AU", "Chats / history", "history"],
    ["AV", "Memories / profile", "memory"], ["AW", "Files created / downloaded", "files"], ["AX", "Forget From Deus", "files"],
    ["AY", "Delete From Computer confirmation", "files"], ["AZ", "80% quota", "memory"], ["BA", "90% quota", "memory"],
    ["BB", "100% quota", "memory"], ["BC", "Quota shrink below use", "memory"], ["BD", "Moved / missing file", "files"],
    ["BE", "Temporary context vs durable memory", "memory"], ["BF", "Observation vs retention", "privacy"], ["BG", "Hebrew layout preview", "home"],
    ["BH", "Hebrew / English mixed bidi", "profile"], ["BI", "High contrast", "home"], ["BJ", "Reduced motion", "home"],
    ["BK", "200% text", "home"], ["BL", "Backend disconnect / reconnect", "errors"], ["BM", "Prototype minimized / hidden", "home"]
  ];

  const PAGE_META = {
    home: ["Home", "בית", "READY", "A calm view of what Deus can do now."],
    conversation: ["Conversation", "שיחה", "CONVERSE", "Ask, clarify, review proposals, and follow verified outcomes."],
    work: ["Active work", "עבודה פעילה", "WORK", "One objective, its current truth, and safe controls."],
    longwork: ["Long-running work", "עבודה ממושכת", "CONTINUITY", "Checkpoints and resource modes for work that outlives a session."],
    history: ["Chats", "שיחות", "HISTORY", "Human-readable history with bounded search, sort, pin, and delete."],
    memory: ["Memory & data", "זיכרון ונתונים", "YOUR DATA", "Manage meaning, retention, quota, and provenance without implementation details."],
    files: ["Files", "קבצים", "CREATED & DOWNLOADED", "Records for files Deus created or downloaded — separate from physical deletion."],
    connections: ["Connections", "חיבורים", "SERVICES", "Provider, organization, account and browser profile are kept distinct."],
    notifications: ["Notifications", "התראות", "CHANNELS", "Local notices and future outbound delivery are different capabilities."],
    remote: ["Remote access", "גישה מרחוק", "UNTRUSTED INPUT", "Remote messages remain proposals until local admission."],
    profile: ["Profile", "פרופיל", "PREFERENCES", "How Deus should interact with you — not identity or authorization."],
    account: ["Account", "חשבון", "DEUS ACCOUNT", "Prototype account states; no live account exists."],
    brain: ["AI brain", "מוח AI", "MODES & AVAILABILITY", "A selected mode is not proof that a component is available."],
    license: ["License / plan", "רישיון / תוכנית", "ENTITLEMENT", "Simulated lifecycle states that never hold user data hostage."],
    privacy: ["Privacy", "פרטיות", "OBSERVE ≠ RETAIN", "Permission, observation, storage, and authorization stay separate."],
    settings: ["Settings", "הגדרות", "PREFERENCES", "Simple product choices with explicit effective state."],
    admin: ["Personal Admin", "מנהל אישי", "PRIVILEGED VIEW", "Deeper diagnostics without additional authority."],
    capabilities: ["Capabilities & availability", "יכולות וזמינות", "TRUTH", "Dynamic component descriptors and exact readiness distinctions."],
    errors: ["Recovery center", "מרכז התאוששות", "CALM RECOVERY", "What happened, what remains safe, and what to do next."]
  };

  function t(en, he) { return state.locale === "he" ? he : en; }
  function esc(value) { return String(value).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c])); }
  function chip(label, tone = "muted") { return `<span class="status-chip state-${tone}">${esc(label)}</span>`; }
  function pageHeader(actions = "") {
    const meta = PAGE_META[state.route] || PAGE_META.home;
    return `<header class="page-header"><div><p class="eyebrow">${esc(meta[2])}</p><h1 class="page-title">${esc(state.locale === "he" ? meta[1] : meta[0])}</h1><p class="page-lede">${esc(meta[3])}</p></div>${actions ? `<div class="page-actions">${actions}</div>` : ""}</header>`;
  }
  function notice(kind, title, body) { return `<div class="notice ${kind}"><span class="notice-icon" aria-hidden="true">${kind === "danger" ? "!" : kind === "warning" ? "△" : kind === "good" ? "✓" : "i"}</span><div><strong>${title}</strong><p>${body}</p></div></div>`; }

  function renderNav() {
    const root = document.getElementById("primary-nav");
    root.innerHTML = NAV.map(group => `<section class="nav-group"><span class="nav-group-label">${esc(group.label[state.locale === "he" ? 1 : 0])}</span>${group.items.map(item => `<button class="nav-item" type="button" data-route="${item[0]}" ${state.route === item[0] ? 'aria-current="page"' : ""}><span class="nav-icon" aria-hidden="true">${item[1]}</span><span>${esc(item[state.locale === "he" ? 3 : 2])}</span>${item[4] ? `<span class="nav-badge" aria-label="${item[4]} items">${item[4]}</span>` : ""}</button>`).join("")}</section>`).join("");
  }

  function homePage() {
    const offline = state.scenario === "N";
    return `${pageHeader(`<button class="button quiet" type="button" data-route="conversation">${t("New conversation", "שיחה חדשה")}</button>`)}
      ${state.scenario === "BM" ? notice("info", "Hidden-state fixture", "The static prototype has no timer, animation, capture, Vision, network, or polling loop. Visibility changes only set a CSS resource hint.") : ""}
      <section class="hero" aria-labelledby="ready-heading">
        <div class="hero-copy">
          <div class="meta-row">${chip(offline ? "LOCAL_ONLY · OFFLINE" : "READY · LOCAL FIXTURE", offline ? "warning" : "good")} ${chip("PROTOTYPE_ONLY_SIMULATED_DATA", "uncertain")}</div>
          <h2 id="ready-heading" class="hero-title">${t("Ready when you are.", "מוכן כשנוח לך.")} <span>${t("Quiet when you are not.", "שקט כשלא צריך.")}</span></h2>
          <p>${t("Continue the report, ask a question, or review work waiting for your approval. Nothing runs without the required local authority.", "אפשר להמשיך את הדוח, לשאול שאלה, או לבדוק עבודה שממתינה לאישור. דבר אינו פועל ללא הסמכות המקומית הנדרשת.")}</p>
          <div class="inline-actions"><button class="button primary" type="button" data-route="conversation">${t("Talk to Deus", "לדבר עם דאוס")}</button><button class="button" type="button" data-route="work">${t("Review active work", "בדיקת עבודה פעילה")}</button></div>
        </div>
        <div class="hero-eye-zone" aria-label="Simulation guide">
          <div class="hero-eye-native-note"><strong>${t("Try a scripted task", "התנסות במשימה מדומה")}</strong>
            <span>${t("Step through a mock conversation, then review a proposal and its outcome. Use sample data only.", "עברו על שיחה מדומה, בחנו הצעה ועקבו אחר התוצאה. השתמשו בנתוני דמה בלבד.")}</span>
            <button class="button" type="button" data-action="start-tour">${t("Start scenario D", "התחלת תרחיש D")}</button>
          </div>
        </div>
      </section>
      <section class="section"><div class="section-heading"><h2>${t("At a glance", "במבט אחד")}</h2><p>${t("This screen is a snapshot of one example.", "מסך זה מתאר מצב לדוגמה.")}</p></div>
        <div class="grid grid-3">
          <article class="card interactive"><div class="card-header"><div><h3 class="card-title">Quarterly research brief</h3><p class="card-subtitle">Last checkpoint 14:32 · 4 of 7 steps</p></div>${chip("WAITING APPROVAL", "warning")}</div><div class="progress-track"><div class="progress-fill" data-progress="57"></div></div><p>Draft sources are ready. Review the account choice before browser work.</p><button class="button quiet" type="button" data-route="work">Review checkpoint</button></article>
          <article class="card interactive"><div class="card-header"><div><h3 class="card-title">Memory & data</h3><p class="card-subtitle">Quota limit — not preallocated</p></div>${chip("4.0 / 5 GiB", "warning")}</div><div class="progress-track"><div class="progress-fill warning" data-progress="80"></div></div><p>Safe regenerable cache can be cleared; durable content will not be silently deleted.</p><button class="button quiet" type="button" data-route="memory">Manage storage</button></article>
          <article class="card interactive"><div class="card-header"><div><h3 class="card-title">Connections</h3><p class="card-subtitle">Appearance is not connectivity proof</p></div>${chip("ATTENTION", "danger")}</div><p>Calendar needs reauthentication. Email and school portal remain disconnected fixtures.</p><button class="button quiet" type="button" data-route="connections">Review connections</button></article>
        </div>
      </section>
      <section class="section grid grid-4">
        <div class="card"><div class="metric">1</div><div class="metric-label">Active objective</div></div>
        <div class="card"><div class="metric">2</div><div class="metric-label">Waiting for you</div></div>
        <div class="card"><div class="metric">0</div><div class="metric-label">Verified completions today</div></div>
        <div class="card"><div class="metric">0</div><div class="metric-label">Real remote deliveries</div></div>
      </section>`;
  }

  function conversationPage() {
    const streaming = state.scenario === "D";
    const proposal = state.scenario === "E";
    const descriptor = fixtures.descriptors[0] || {};
    return `${pageHeader(`<button class="button quiet" type="button" data-action="clear-chat">${t("Clear draft", "ניקוי טיוטה")}</button>`)}
      <div class="message-list">
        <article class="message user"><div class="message-avatar" aria-hidden="true">EN</div><div class="message-bubble"><p>Prepare the quarterly research brief and ask before using a work account.</p><div class="message-meta">You · 14:28</div></div></article>
        <article class="message"><div class="message-avatar" aria-hidden="true">D</div><div class="message-bubble"><p>I can prepare the local outline now. Browser work needs an explicit account choice because personal, work, and school profiles are available.</p><div class="message-meta">Deus · ${chip("INFERRED", "uncertain")} ${chip("NO EFFECT", "muted")}</div></div></article>
        ${proposal ? `<article class="message"><div class="message-avatar" aria-hidden="true">D</div><div class="message-bubble"><div class="card-header"><div><h3 class="card-title">Proposed action</h3><p class="card-subtitle">Open the work browser profile and inspect the calendar</p></div>${chip("AWAITING AUTHORIZATION", "warning")}</div><p>No action has run. Account identity is not authorization.</p><div class="inline-actions"><button class="button primary" type="button" data-action="authorize-proposal">Review & authorize</button><button class="button" type="button" data-action="deny-proposal">Deny</button></div></div></article>` : ""}
        ${streaming ? `<article class="message"><div class="message-avatar" aria-hidden="true">D</div><div class="message-bubble"><div class="card-header"><div><h3 class="card-title">Deterministic component fixture</h3><p class="card-subtitle">${esc(descriptor.display_name || descriptor.component_id || "Fixture unavailable")}</p></div>${chip("STREAMING · SIMULATED", "info")}</div><p id="fixture-stream-copy">${t("Simulated event", "אירוע מדומה")} ${state.fixtureStep + 1} / 4</p><div class="progress-track"><div class="progress-fill" data-progress="${Math.min(100, (state.fixtureStep + 1) * 25)}"></div></div><div class="inline-actions" data-format="s0"><button class="button" type="button" data-action="next-fixture">${state.fixtureStep === 3 ? t("Review proposal", "בדיקת ההצעה") : "Next fixture event"}</button><button class="button danger" type="button" data-action="cancel-fixture">Cancel</button></div></div></article>` : ""}
        <article class="message"><div class="message-avatar" aria-hidden="true">D</div><div class="message-bubble"><p>The local outline is drafted. Source verification is still pending, so the work is not complete.</p><div class="message-meta">Deus · ${chip("PARTIAL", "warning")} ${chip("VERIFICATION PENDING", "info")}</div></div></article>
      </div>
      <form class="composer" data-action="composer"><label class="sr-only" for="message-input">Message Deus</label><textarea id="message-input" placeholder="${t("Ask Deus…", "לשאול את דאוס…")}"></textarea><button class="button primary" type="submit">${t("Send", "שליחה")}</button></form>`;
  }

  function workPage() {
    const fixed = {G:"EXECUTING",H:"VERIFYING",I:"VERIFIED",J:"PARTIAL",K:"UNCERTAIN_STALE"};
    const scenarioState = fixed[state.scenario] || state.taskState;
    const cancelled = scenarioState === "CANCELLED";
    const paused = scenarioState === "PAUSED_USER_RETURNED";
    const done = scenarioState === "VERIFIED";
    const advance = ["G","H"].includes(state.scenario);
    const controls = cancelled || fixed[state.scenario]
      ? '<button type="button" class="button" data-action="start-over">' + t("Restart example","התחלה מחדש") + '</button>'
      : '<button class="button" type="button" data-action="pause-task">' + (paused ? "Resume" : "Pause") + '</button><button class="button danger" type="button" data-action="stop-task">Stop</button>';
    const tone = scenarioState.includes("VERIFIED") ? "good" : scenarioState.includes("EXECUT") || scenarioState.includes("VERIFY") ? "info" : scenarioState.includes("PARTIAL") ? "warning" : scenarioState.includes("UNCERTAIN") ? "uncertain" : "warning";
    return `${pageHeader(controls)}
      <section class="card"><div class="card-header"><div><p class="eyebrow">CURRENT OBJECTIVE</p><h2 class="page-title">Prepare the quarterly research brief</h2><p class="card-subtitle">Workspace: Local report · Work mode: SHARED_INTERACTIVE</p></div>${chip(scenarioState.replaceAll("_", " "), tone)}</div>
        ${scenarioState === "UNCERTAIN_STALE" ? notice("warning", "State may be stale", "Backend generation changed. Mutation controls remain unavailable until a fresh authoritative snapshot reconciles.") : ""}
        ${scenarioState === "PARTIAL" ? notice("warning", "Completed only in part", "The outline exists, but two sources could not be independently verified. This is not a verified completion.") : ""}
        <div class="progress-track"><div class="progress-fill ${scenarioState === "VERIFIED" ? "good" : ""}" data-progress="${scenarioState === "VERIFIED" ? 100 : 57}"></div></div>
        <div class="meta-row" data-format="s0"><span>${t("Simulated outcome only","תוצאה מדומה בלבד")}</span></div>
      </section>
      <section class="section"><div class="section-heading"><h2>Workflow</h2><p>${t("Stages of the sample task", "שלבי המשימה לדוגמה")}</p></div><div class="workflow" aria-label="Task workflow">
        <div class="workflow-step complete"><span class="step-number">01</span><strong>Request</strong><small>Captured</small></div>
        <div class="workflow-step complete"><span class="step-number">02</span><strong>Inspect</strong><small>Local context</small></div>
        <div class="workflow-step complete"><span class="step-number">03</span><strong>Plan</strong><small>7 bounded steps</small></div>
        <div class="workflow-step ${done || advance ? "complete" : "current"}"><span class="step-number">04</span><strong>Permission</strong><small>${done || advance ? t("Sample selected","נבחרה דוגמה") : "Account choice"}</small></div>
        <div class="workflow-step ${done || scenarioState === "VERIFYING" ? "complete" : advance ? "current" : ""}"><span class="step-number">05</span><strong>Action</strong><small>${advance || done ? t("Simulation","הדמיה") : "Not started"}</small></div>
        <div class="workflow-step ${done ? "complete" : scenarioState === "VERIFYING" ? "current" : ""}"><span class="step-number">06</span><strong>Verify</strong><small>${done ? t("Sample checked","הדוגמה נבדקה") : "Independent evidence"}</small></div>
      </div></section>
      ${advance || done || fixed[state.scenario] || cancelled || paused ?
        '<section class="section card"><p>' + (advance ? t("Advance one simulated step at a time.", "אפשר לקדם את ההדמיה שלב אחר שלב.") :
           done ? t("Sample completed. No real account was accessed.", "הדוגמה הושלמה. לא התבצעה גישה לחשבון אמיתי.") :
           t("The example is on hold or closed. No action is running.", "הדוגמה בהמתנה או הסתיימה. אין פעולה פעילה.")) +
        '</p>' + (advance ? '<button type="button" class="button primary" data-action="next-task-state">'+ t("Next simulated step","השלב המדומה הבא") + '</button>' : "") + '</section>' :
        `      <section class="section grid grid-2"><article class="card"><div class="card-header"><div><h3 class="card-title">Current checkpoint</h3><p class="card-subtitle">Safe to resume after restart</p></div>${chip("CHECKPOINTED", "good")}</div><div class="timeline"><div class="timeline-row complete"><span class="timeline-dot"></span><div class="timeline-copy"><strong>Objective and scope saved</strong><small>No transcript-only recovery</small></div><span class="timeline-time">14:20</span></div><div class="timeline-row complete"><span class="timeline-dot"></span><div class="timeline-copy"><strong>Local outline drafted</strong><small>Hash and workspace identity retained</small></div><span class="timeline-time">14:24</span></div><div class="timeline-row current"><span class="timeline-dot"></span><div class="timeline-copy"><strong>Waiting for account selection</strong><small>No silent selection from history</small></div><span class="timeline-time">Now</span></div></div></article>
        <article class="card"><div class="card-header"><div><h3 class="card-title">What happens next</h3><p class="card-subtitle">Expected user action</p></div>${chip("WAITING USER", "warning")}</div><p>Choose personal, work, or school context. Authentication, 2FA, and CAPTCHA remain human boundaries.</p><button class="button primary" type="button" data-action="choose-account">Choose account</button></article></section>`}`;
  }

  function longWorkPage() {
    const selected = state.scenario === "AL" ? "BACKGROUND_ECO" : state.scenario === "AM" ? "DEDICATED_AWAY" : "SHARED_INTERACTIVE";
    return `${pageHeader(`<button class="button" type="button" data-action="pause-task">Pause all</button>`)}
      ${state.scenario === "AN" ? notice("warning", "You returned", "Background work was paused and demoted to preserve foreground responsiveness. Permission, privacy, safety, quality floor, verification, and cancellation did not change.") : ""}
      ${state.scenario === "AO" ? notice("good", "Checkpoint ready", "The last verified milestone, workspace identity, pending steps, retry budget, and expected next action are preserved.") : ""}
      <div class="grid grid-2">
        ${[
          ["SHARED_INTERACTIVE","Shared interactive","Stays responsive while you work. Optional compute yields immediately."],
          ["BACKGROUND_ECO","Background eco","Lower concurrency and decorative refresh while you keep using the machine."],
          ["DEDICATED_AWAY","Dedicated away","Uses approved headroom while you are away; demotes when you return."],
          ["SCHEDULED_NIGHT","Scheduled night","Runs only inside a user-defined schedule and checkpoints before sleep."]
        ].map(m => `<article class="card mode-card ${selected === m[0] ? "selected" : ""}"><span class="mode-code">${m[0]}</span><h3>${m[1]}</h3><p>${m[2]}</p>${selected === m[0] ? chip("SELECTED MODE", "info") : `<button class="button quiet" type="button" data-action="select-mode" data-mode="${m[0]}">Preview mode</button>`}</article>`).join("")}
      </div>
      <section class="section card"><div class="card-header"><div><h2 class="card-title">Research brief · 4 of 7 steps</h2><p class="card-subtitle">Last verified milestone 14:24 · checkpoint 14:32</p></div>${chip(selected, "info")}</div><div class="progress-track"><div class="progress-fill" data-progress="57"></div></div><div class="grid grid-4" data-format="s1"><div><span class="field-label">Resource state</span><strong>Within shared budget</strong></div><div><span class="field-label">Why waiting</span><strong>Account selection</strong></div><div><span class="field-label">Expected next</span><strong>User chooses profile</strong></div><div><span class="field-label">Notify</span><strong>Milestones only</strong></div></div><div class="inline-actions" data-format="s2"><button class="button" type="button">Resume safely</button><button class="button" type="button">Retry last recoverable step</button><button class="button danger" type="button">Cancel work</button></div></section>`;
  }

  const chatRows = ["Quarterly research brief","תכנון סוף השבוע בירושלים","Compare local model options","Project handoff notes","Follow up with Maya","Storage and retention review","Calendar conflict check","Résumé formatting ideas","תיקון הגדרות פרטיות","Workshop agenda","Downloaded file review","Browser account choice","Hardware-aware work modes","License rights summary"];
  function historyPage() {
    return `${pageHeader(`<button class="button primary" type="button" data-route="conversation">New chat</button>`)}<div class="search-row"><label class="sr-only" for="chat-search">Search chats</label><input id="chat-search" class="search-input" type="search" placeholder="Search titles…"><select class="field-select" aria-label="Sort chats"><option>Last activity</option><option>Created date</option><option>Title</option></select><select class="field-select" aria-label="Filter chats"><option>All chats</option><option>Pinned</option><option>With files</option></select></div><div id="chat-list" class="list" aria-label="Conversation history">${chatRows.map((title, i) => `<button class="list-row" type="button" data-chat-title="${esc(title)}"><span class="list-icon" aria-hidden="true">${i < 2 ? "★" : "◌"}</span><span class="list-copy"><strong>${esc(title)}</strong><small>${i % 3 === 0 ? "Related task · 2 files" : "Conversation"}</small></span><span class="list-meta">${i === 0 ? "Today 14:32" : `${i + 2} Aug`}<br>${i < 2 ? "Pinned" : ""}</span></button>`).join("")}</div>`;
  }

  function memoryPage() {
    const pct = state.scenario === "AZ" ? 80 : state.scenario === "BA" ? 90 : state.scenario === "BB" ? 100 : 92;
    const used = pct === 80 ? "4.0" : pct === 90 ? "4.5" : pct === 100 ? "5.0" : "4.6";
    const tone = pct >= 100 ? "danger" : pct >= 90 ? "warning" : "info";
    return `${pageHeader(`<button class="button" type="button">Export my data</button><button class="button danger" type="button" data-action="delete-data">Delete personal data</button>`)}
      ${state.scenario === "BC" ? notice("warning", "Requested quota cannot apply yet", "Current use is 3 GiB and the requested quota is 1 GiB. Choose approximately 2 GiB to remove, manage storage, or cancel. Nothing is deleted automatically.") : ""}
      ${pct === 100 ? notice("danger", "Memory & Data is full", "Durable content will not be silently deleted. Clear safe regenerable cache, manage storage, or continue in a truthful bounded session-only mode.") : pct >= 90 ? notice("warning", "High usage", "You are close to the 5 GiB limit. The limit is not physical preallocation.") : ""}
      <div class="grid grid-2"><section class="card"><div class="card-header"><div><h2 class="card-title">Personal Memory & Data</h2><p class="card-subtitle">Quota limit · not preallocated</p></div>${chip(`${pct}% · ${pct >= 100 ? "FULL" : pct >= 90 ? "HIGH USAGE" : "APPROACHING QUOTA"}`, tone)}</div><div class="metric">${used} GiB <span data-format="s3">/ 5 GiB</span></div><div class="storage-bar" aria-label="Storage category breakdown"><span class="storage-chats" data-format="s4"></span><span class="storage-memory" data-format="s5"></span><span class="storage-index" data-format="s6"></span><span class="storage-cache" data-format="s7"></span><span class="storage-files" data-format="s5"></span></div><div class="legend"><div class="legend-row"><span class="legend-key" data-format="s8"><span class="legend-dot"></span>Chats</span><strong>420 MiB</strong></div><div class="legend-row"><span class="legend-key" data-format="s9"><span class="legend-dot"></span>Memories & profile</span><strong>35 MiB</strong></div><div class="legend-row"><span class="legend-key" data-format="s10"><span class="legend-dot"></span>Knowledge index</span><strong>1.8 GiB</strong></div><div class="legend-row"><span class="legend-key" data-format="s11"><span class="legend-dot"></span>Regenerable cache</span><strong>2.1 GiB</strong></div><div class="legend-row"><span class="legend-key" data-format="s12"><span class="legend-dot"></span>File references</span><strong>8 MiB</strong></div></div><div class="inline-actions" data-format="s2"><button class="button primary" type="button">Manage storage</button><button class="button" type="button">Clear safe cache</button></div></section>
      <section class="card"><div class="card-header"><div><h2 class="card-title">Storage truth</h2><p class="card-subtitle">Different budgets remain separate</p></div>${chip("PROTOTYPE", "uncertain")}</div><div class="list"><div class="list-row"><span class="list-icon">A</span><span class="list-copy"><strong>Application size</strong><small>Program files</small></span><span class="list-meta">Separate</span></div><div class="list-row"><span class="list-icon">M</span><span class="list-copy"><strong>Model storage</strong><small>Not Personal Memory</small></span><span class="list-meta">0 configured</span></div><div class="list-row"><span class="list-icon">D</span><span class="list-copy"><strong>Personal Memory & Data</strong><small>Counts against your chosen limit</small></span><span class="list-meta">${used} GiB</span></div><div class="list-row"><span class="list-icon">↯</span><span class="list-copy"><strong>Free disk / headroom</strong><small>Future dynamic safe maximum</small></span><span class="list-meta">Observed separately</span></div></div></section></div>
      <section class="section grid grid-2"><article class="card"><div class="card-header"><div><h3 class="card-title">Temporary context</h3><p class="card-subtitle">Available only for the current session</p></div>${chip("NOT RETAINED", "info")}</div><p>Transient page context and recent conversation turns. Observation does not make this durable memory.</p></article><article class="card"><div class="card-header"><div><h3 class="card-title">Durable memory</h3><p class="card-subtitle">User-controlled, sourced, correctable</p></div>${chip("3 ITEMS · SIMULATED", "uncertain")}</div><div class="list"><div class="list-row"><span class="list-icon">◇</span><span class="list-copy"><strong>Prefers concise status summaries</strong><small>Source: profile correction · fresh</small></span><button class="button quiet" type="button">Review</button></div><div class="list-row"><span class="list-icon">◇</span><span class="list-copy"><strong>Primary language: Hebrew</strong><small>Source: explicit preference · certain</small></span><button class="button quiet" type="button">Correct</button></div></div></article></section>`;
  }

  const fileRows = [
    ["Quarterly-brief.docx","Created by Deus","1.8 MiB","PRESENT"], ["sources.csv","Downloaded by Deus","84 KiB","PRESENT"], ["meeting-notes.pdf","Created by Deus","2.4 MiB","MOVED"], ["diagram.png","Downloaded by Deus","612 KiB","MISSING"], ["archive.zip","Downloaded by Deus","18 MiB","UNKNOWN"]
  ];
  function filesPage() {
    return `${pageHeader(`<button class="button quiet" type="button">Filter</button>`)}
      ${state.scenario === "BD" ? notice("warning", "A referenced file moved or is missing", "Deus retains only a record until the path is re-resolved. Missing does not mean deleted and UNKNOWN is not PRESENT.") : ""}
      <div class="data-table-wrap"><table class="data-table"><thead><tr><th>File</th><th>Origin</th><th>Related work</th><th>Size</th><th>Physical state</th><th>Actions</th></tr></thead><tbody>${fileRows.map((r,i) => `<tr><td><strong>${r[0]}</strong><br><small>${i % 2 ? "Downloaded 18 Aug" : "Created today"}</small></td><td>${r[1]}</td><td>${i < 2 ? "Quarterly research" : "Project archive"}</td><td>${r[2]}</td><td>${chip(r[3], r[3] === "PRESENT" ? "good" : r[3] === "MISSING" ? "danger" : "warning")}</td><td><button class="button quiet" type="button" data-action="forget-file" data-file="${r[0]}">Forget</button> <button class="button danger" type="button" data-action="delete-file" data-file="${r[0]}">Delete</button></td></tr>`).join("")}</tbody></table></div>
      <section class="section grid grid-2"><article class="card"><h3 class="card-title">Forget From Deus</h3><p>Removes the remembered reference and its product record. It never deletes the physical file from the computer.</p>${chip("MEMORY RECORD ONLY", "info")}</article><article class="card"><h3 class="card-title">Delete From Computer</h3><p>A separate future protected filesystem effect with exact target, permission, and independent result verification.</p>${chip("PHYSICAL FILE EFFECT · NOT IMPLEMENTED", "danger")}</article></section>`;
  }

  function connectionsPage() {
    const reauth = state.scenario === "X";
    const choose = state.scenario === "Y";
    const auth = ["Z","AA","AB"].includes(state.scenario);
    if (choose) queueMicrotask(() => openAccountDialog());
    const block = state.scenario === "AA" ? "WAITING 2FA" : state.scenario === "AB" ? "WAITING CAPTCHA" : "WAITING AUTHENTICATION";
    return `${pageHeader(`<button class="button primary" type="button" disabled>Add connection</button>`)}
      ${auth ? notice("warning", block, "Continue in the provider's official sign-in surface. Deus never displays or retains passwords, OTPs, cookies, or tokens in this prototype.") : ""}
      <div class="grid grid-3">
        <article class="card"><div class="card-header"><div><h3 class="card-title">Calendar</h3><p class="card-subtitle">Example Work Org · work identity</p></div>${chip(reauth ? "REAUTH REQUIRED" : "DISCONNECTED", reauth ? "danger" : "muted")}</div><dl><dt class="field-label">Browser profile</dt><dd class="ltr-isolate">Work profile</dd><dt class="field-label">Permissions</dt><dd>Calendar read · not granted</dd><dt class="field-label">Last health</dt><dd>Simulated · 2 days stale</dd></dl><button class="button" type="button" disabled>Reconnect later</button></article>
        <article class="card"><div class="card-header"><div><h3 class="card-title">Email provider</h3><p class="card-subtitle">No organization selected</p></div>${chip("NOT CONFIGURED", "muted")}</div><p>No mailbox is connected. The screen's presence is not proof of connectivity.</p><div class="meta-row">${chip("PRIVATE", "info")} ${chip("COST UNKNOWN", "warning")}</div></article>
        <article class="card"><div class="card-header"><div><h3 class="card-title">School portal</h3><p class="card-subtitle">School account · browser binding absent</p></div>${chip("OFFLINE", "warning")}</div><p>Account identity is recorded as simulated metadata only. It grants no authorization.</p></article>
      </div>
      <section class="section card"><div class="card-header"><div><h2 class="card-title">Browser account continuity</h2><p class="card-subtitle">Never select by proximity or history alone</p></div>${chip("WAITING USER SELECTION", "warning")}</div><p>When multiple accounts could satisfy a task, Deus asks: <strong>Which account should I use?</strong></p><button class="button primary" type="button" data-action="choose-account">Choose account</button></section>`;
  }

  function notificationsPage() {
    const failed = state.scenario === "AH";
    return `${pageHeader(`<button class="button" type="button">Quiet hours</button>`)}
      ${failed ? notice("danger", "Delivery failed", "The future provider rejected the simulated event. The task remains complete locally; delivery is not claimed. Review endpoint verification or retry safely.") : ""}
      <div class="grid grid-2"><section class="card"><div class="card-header"><div><h2 class="card-title">Notification email</h2><p class="card-subtitle ltr-isolate">demo-notify</p></div>${chip("UNVERIFIED · SIMULATED", "warning")}</div><div class="list"><div class="list-row"><span class="list-icon">⌁</span><span class="list-copy"><strong>Preferred channel</strong><small>Future email endpoint</small></span><span class="list-meta">Disabled</span></div><div class="list-row"><span class="list-icon">◷</span><span class="list-copy"><strong>Quiet hours</strong><small>Asia/Jerusalem</small></span><span class="list-meta">22:00–07:00</span></div><div class="list-row"><span class="list-icon">◈</span><span class="list-copy"><strong>Detail level</strong><small>Privacy-redacted</small></span><span class="list-meta">Summary only</span></div></div><button class="button" type="button">Change & reverify</button></section>
      <section class="card"><div class="card-header"><div><h2 class="card-title">Delivery truth</h2><p class="card-subtitle">One state never impersonates another</p></div>${chip("PROTOTYPE", "uncertain")}</div><div class="timeline"><div class="timeline-row complete"><span class="timeline-dot"></span><div class="timeline-copy"><strong>QUEUED</strong><small>Local event accepted into a bounded queue</small></div></div><div class="timeline-row complete"><span class="timeline-dot"></span><div class="timeline-copy"><strong>API ACCEPTED</strong><small>A future provider may accept a request</small></div></div><div class="timeline-row ${failed ? "" : "current"}"><span class="timeline-dot"></span><div class="timeline-copy"><strong>${failed ? "DELIVERY FAILED" : "DELIVERED — NOT OBSERVED"}</strong><small>${failed ? "Exact recovery is required" : "API success is not a delivery receipt"}</small></div></div></div></section></div>
      <section class="section"><div class="section-heading"><h2>Event classes</h2><p>Capabilities remain separate.</p></div><div class="grid grid-4">${["Task completed","Waiting for user","Permission blocker","Security / privacy","Milestone","Resource pause","Provider unavailable","License attention"].map(x => `<div class="card soft">${x}</div>`).join("")}</div></section>`;
  }

  function remotePage() {
    const stale = state.scenario === "AJ";
    return `${pageHeader(`<button class="button primary" type="button" disabled>Pair device</button>`)}
      ${notice("warning", "Prototype only — no remote channel", "No socket, pairing, inbound event, remote effect, or background heartbeat exists. Every fixture is event-driven local data.")}
      <div class="grid grid-2"><section class="card"><div class="card-header"><div><h2 class="card-title">Phone · personal</h2><p class="card-subtitle">Opaque simulated endpoint · last activity 3 days ago</p></div>${chip(stale ? "REVOKED / STALE" : "PAIRING NOT CONFIGURED", stale ? "danger" : "muted")}</div><dl><dt class="field-label">Allowed low-risk classes</dt><dd>STATUS · PAUSE · STOP · CANCEL · safe RESUME · summary</dd><dt class="field-label">Security</dt><dd>Freshness, nonce, replay, profile, device, and local admission required later</dd></dl><button class="button danger" type="button" disabled>Remove device</button></section>
      <section class="card"><div class="card-header"><div><h2 class="card-title">Inbound proposal fixture</h2><p class="card-subtitle">“Pause the research task”</p></div>${chip("UNTRUSTED TASK PROPOSAL", "warning")}</div><div class="timeline"><div class="timeline-row complete"><span class="timeline-dot"></span><div class="timeline-copy"><strong>Envelope observed</strong><small>No direct effect</small></div></div><div class="timeline-row current"><span class="timeline-dot"></span><div class="timeline-copy"><strong>Local admission required</strong><small>Product, permission, safety, resource, and effect owners decide</small></div></div><div class="timeline-row"><span class="timeline-dot"></span><div class="timeline-copy"><strong>Locally verified effect</strong><small>Not executed in Task 4</small></div></div></div></section></div>`;
  }

  function profilePage() {
    return `${pageHeader(`<button class="button primary" type="button">Save preview</button>`)}
      ${state.scenario === "BH" ? notice("info", "Mixed Bidi fixture", `Hebrew label with explicit LTR identity: <span class="ltr-isolate">demo-user · [sample phone] · report.txt · sha256:8b93</span>`) : ""}
      <div class="grid grid-2"><section class="card"><h2 class="card-title">Interaction preferences</h2><div class="list" data-format="s0"><div class="list-row"><span class="list-icon">○</span><span class="list-copy"><strong>Preferred name</strong><small>How Deus addresses you</small></span><span class="list-meta">Guest</span></div><div class="list-row"><span class="list-icon">א</span><span class="list-copy"><strong>Language</strong><small>Interface and explanations</small></span><span class="list-meta">עברית + English</span></div><div class="list-row"><span class="list-icon">↯</span><span class="list-copy"><strong>Proactivity</strong><small>Prepare quietly; ask before effects</small></span><span class="list-meta">Balanced</span></div></div></section><section class="card"><h2 class="card-title">Memory preferences</h2>${notice("info", "Profile is not Account", "Preferences do not prove contact ownership, identity recognition, connection, or authorization.")}<div class="list"><div class="list-row"><span class="list-icon">◇</span><span class="list-copy"><strong>Remember explicit preferences</strong><small>Sourced and correctable</small></span><span class="list-meta">Preview on</span></div><div class="list-row"><span class="list-icon">◈</span><span class="list-copy"><strong>Temporary observation</strong><small>Not durable by default</small></span><span class="list-meta">Ephemeral</span></div></div></section></div>`;
  }

  function accountPage() {
    const status = state.scenario === "U" ? "VERIFICATION PENDING" : state.scenario === "V" ? "VERIFIED · SIMULATED" : "NOT CONFIGURED";
    const tone = state.scenario === "V" ? "uncertain" : state.scenario === "U" ? "warning" : "muted";
    return `${pageHeader()}${notice("warning", "No real Deus Account exists", "PROTOTYPE_ONLY_SIMULATED_DATA. No account was created and no verification, OAuth, credential, or network activity occurred.")}<div class="grid grid-2"><section class="card"><div class="card-header"><div><h2 class="card-title">Deus Account</h2><p class="card-subtitle ltr-isolate">demo-account</p></div>${chip(status, tone)}</div><p>Account email identifies a future Deus account. It is distinct from the notification email endpoint.</p><button class="button primary" type="button" disabled>Create account later</button></section><section class="card"><h2 class="card-title">Contact endpoints</h2><div class="list" data-format="s0"><div class="list-row"><span class="list-icon">@</span><span class="list-copy"><strong>Notification email</strong><small class="ltr-isolate">demo-notify</small></span>${chip("UNVERIFIED", "warning")}</div><div class="list-row"><span class="list-icon">☎</span><span class="list-copy"><strong>Phone</strong><small class="ltr-isolate">[sample phone]</small></span>${chip("REVERIFICATION REQUIRED", "danger")}</div></div><p class="card-subtitle">Changing an endpoint always resets verification. It never becomes instantly verified.</p></section></div>`;
  }

  function brainPage() {
    const selected = state.scenario === "AD" ? "HYBRID_BYOK" : state.scenario === "AE" ? "EXTERNAL_FIRST" : "LOCAL_ONLY";
    return `${pageHeader()}${state.scenario === "O" ? notice("danger", "No compatible component", "Waiting longer cannot fix a model capability limit. Select a capable approved component later or change the task.") : ""}<div class="grid grid-3">${[
      ["LOCAL_ONLY","Local only","Approved local components only.","AVAILABLE AS MODE · COMPONENTS NOT LOADED","info"],
      ["HYBRID_BYOK","Hybrid · bring your own key","Future selective provider use with privacy and cost controls.","NOT CONFIGURED","warning"],
      ["EXTERNAL_FIRST","External first","Future external semantic brain with local effect authority.","PROVIDER UNAVAILABLE","danger"]
    ].map(m => `<article class="card mode-card ${selected === m[0] ? "selected" : ""}"><span class="mode-code">${m[0]}</span><h3>${m[1]}</h3><p>${m[2]}</p>${chip(selected === m[0] ? "SELECTED MODE" : m[3], selected === m[0] ? "info" : m[4])}</article>`).join("")}</div><section class="section card">${notice("info", "Mode, availability, and configuration are separate", "A consumer ChatGPT, Claude, or other subscription is not API entitlement. No provider is configured or contacted.")}<div class="grid grid-4" data-format="s0">${["AVAILABLE","NOT CONFIGURED","BLOCKED BY POLICY","BLOCKED BY COST","BLOCKED BY PRIVACY","OFFLINE","PROVIDER UNAVAILABLE","MODEL CAPABILITY LIMIT"].map((x,i) => `<div class="card soft">${chip(x, i === 0 ? "good" : i > 5 ? "danger" : "warning")}</div>`).join("")}</div></section>`;
  }

  function licensePage() {
    const status = state.scenario === "AQ" ? "GRACE PERIOD" : state.scenario === "AR" ? "EXPIRED · LIMITED MODE" : state.scenario === "AS" ? "SERVER UNAVAILABLE" : "ACTIVE · SIMULATED";
    const tone = state.scenario === "AP" ? "uncertain" : state.scenario === "AQ" ? "warning" : "danger";
    return `${pageHeader()}${notice("warning", "Simulated entitlement display", "No payment, activation, redeem, signed assertion, license server, or permanent authority exists.")}<div class="grid grid-2"><section class="card"><div class="card-header"><div><p class="eyebrow">DEUS PERSONAL · PROTOTYPE</p><h2 class="page-title">${status}</h2><p class="card-subtitle">1 seat · 1 device · period unavailable</p></div>${chip(status, tone)}</div><dl><dt class="field-label">License server reachability</dt><dd>${state.scenario === "AS" ? "Unavailable — no polling" : "Not contacted"}</dd><dt class="field-label">Offline state</dt><dd>${state.scenario === "AQ" ? "Grace fixture · 4 days" : "Not authoritative"}</dd><dt class="field-label">Device transfer</dt><dd>Not implemented</dd></dl><button class="button" type="button" disabled>Redeem later</button></section><section class="card"><h2 class="card-title">Your rights remain available</h2><p>License failure may later limit licensed features. It never removes core safety or ownership controls.</p><div class="rights-grid"><div class="right-item">Stop</div><div class="right-item">Export</div><div class="right-item">Delete data</div><div class="right-item">Uninstall</div><div class="right-item">Recovery</div><div class="right-item">Access user data</div></div></section></div>`;
  }

  function privacyPage() {
    return `${pageHeader()}<div class="grid grid-2"><section class="card"><div class="card-header"><div><h2 class="card-title">Observation</h2><p class="card-subtitle">What may be sensed right now</p></div>${chip("INACTIVE", "muted")}</div><div class="list"><div class="list-row"><span class="list-icon">▣</span><span class="list-copy"><strong>Screen observation</strong><small>No continuous screenshots or Vision</small></span><span class="list-meta">Off</span></div><div class="list-row"><span class="list-icon">◉</span><span class="list-copy"><strong>Microphone stream</strong><small>Raw audio not retained</small></span><span class="list-meta">Off</span></div><div class="list-row"><span class="list-icon">◌</span><span class="list-copy"><strong>Camera</strong><small>No face recognition claim</small></span><span class="list-meta">Off</span></div></div></section><section class="card"><div class="card-header"><div><h2 class="card-title">Data retained</h2><p class="card-subtitle">A separate user-controlled decision</p></div>${chip("3 SIMULATED MEMORIES", "uncertain")}</div>${notice("info", "Observation is not storage", "Storage is not permission. Neither observation nor recognized identity grants authorization.")}<button class="button" type="button" data-route="memory">Review retained data</button></section></div><section class="section card"><h2 class="card-title">Four separate gates</h2><div class="workflow"><div class="workflow-step"><span class="step-number">01</span><strong>Permission</strong><small>May observe?</small></div><div class="workflow-step"><span class="step-number">02</span><strong>Observation</strong><small>Active sensor?</small></div><div class="workflow-step"><span class="step-number">03</span><strong>Retention</strong><small>Store meaning?</small></div><div class="workflow-step"><span class="step-number">04</span><strong>Authorization</strong><small>May act?</small></div></div></section>`;
  }

  function settingsPage() {
    return `${pageHeader()}<div class="grid grid-2"><section class="card"><h2 class="card-title">Experience</h2><div class="list" data-format="s0"><button class="list-row" type="button" data-action="open-appearance"><span class="list-icon">◐</span><span class="list-copy"><strong>Appearance & accessibility</strong><small>Theme, contrast, motion, text size</small></span><span class="list-meta">${state.theme}</span></button><button class="list-row" type="button" data-route="profile"><span class="list-icon">○</span><span class="list-copy"><strong>Profile</strong><small>Language, proactivity, memory choices</small></span><span class="list-meta">›</span></button><button class="list-row" type="button" data-route="privacy"><span class="list-icon">◈</span><span class="list-copy"><strong>Privacy</strong><small>Observation and retention</small></span><span class="list-meta">›</span></button></div></section><section class="card"><h2 class="card-title">System</h2><div class="list" data-format="s0"><button class="list-row" type="button" data-route="brain"><span class="list-icon">✦</span><span class="list-copy"><strong>AI brain</strong><small>Mode vs availability</small></span><span class="list-meta">LOCAL_ONLY</span></button><button class="list-row" type="button" data-route="notifications"><span class="list-icon">♢</span><span class="list-copy"><strong>Notifications</strong><small>Quiet hours and detail</small></span><span class="list-meta">Off</span></button><button class="list-row" type="button" data-route="admin"><span class="list-icon">⌗</span><span class="list-copy"><strong>Personal Admin</strong><small>Privileged diagnostics</small></span><span class="list-meta">›</span></button></div></section></div>`;
  }

  function adminPage() {
    return `${pageHeader()}${notice("warning", "Privileged visibility does not grant authority", "No credential, OTP, token, raw message body, unrelated private memory, activation secret, or payment data is exposed.")}<div class="grid grid-4"><div class="card"><div class="metric">${fixtures.descriptors.length}</div><div class="metric-label">Dynamic fixtures</div></div><div class="card"><div class="metric">0</div><div class="metric-label">Real models loaded</div></div><div class="card"><div class="metric">0</div><div class="metric-label">Network probes</div></div><div class="card"><div class="metric">0</div><div class="metric-label">Authority grants from UI</div></div></div><section class="section grid grid-2"><article class="card"><h2 class="card-title">Resource attribution</h2><div class="list" data-format="s0"><div class="list-row"><span class="list-icon">CPU</span><span class="list-copy"><strong>Prototype renderer</strong><small>Event-driven · no idle timer</small></span><span class="list-meta">Observe externally</span></div><div class="list-row"><span class="list-icon">GPU</span><span class="list-copy"><strong>Materials</strong><small>Static; adaptive fallback</small></span><span class="list-meta">No fixed GPU</span></div><div class="list-row"><span class="list-icon">NET</span><span class="list-copy"><strong>Prototype channels</strong><small>No provider polling or sockets</small></span><span class="list-meta">None</span></div></div></article><article class="card"><h2 class="card-title">Authority route</h2><div class="code">UI request → Task-3 typed IPC later → Product / Safety / Resource / Effect owner → authoritative receipt → independent verification → visible state</div><p>Raw schema versions, IDs, and sequence counters stay in Admin-only diagnostics and are never ordinary-user navigation.</p></article></section>`;
  }

  function capabilitiesPage() {
    const lifecycle = ["DISCOVERED","CONFIGURED","INSTALLED","INTEGRITY VERIFIED","COMPATIBLE","AVAILABLE","ADMITTED","LOADING","READY","STREAMING","DEGRADED","BLOCKED","UNSUPPORTED","FAILED","UNLOADING","UNLOADED"];
    return `${pageHeader()}${notice("info", "Descriptor-driven fixture inventory", `Generated from Task-3 configuration (${esc(fixtures.source || "unknown")}). Adding a category changes fixture data, not shell source, navigation, process, or authority architecture.`)}<div class="grid grid-3">${fixtures.descriptors.map(d => `<article class="card"><div class="card-header"><div><h2 class="card-title">${esc(d.display_name || d.component_id)}</h2><p class="card-subtitle ltr-isolate">${esc(d.component_id)}</p></div>${chip(String(d.lifecycle_state || "unknown").toUpperCase(), "info")}</div><div class="meta-row">${chip(d.category || "unknown", "muted")} ${chip((d.network_state || "unknown").toUpperCase(), d.network_state === "disabled" ? "good" : "warning")}</div><dl><dt class="field-label">Roles</dt><dd>${esc((d.roles || []).join(", "))}</dd><dt class="field-label">Languages</dt><dd>${esc((d.languages || []).join(", "))}</dd><dt class="field-label">Authority granted</dt><dd>${d.authority_granted ? chip("YES — INVALID", "danger") : chip("NO", "good")}</dd></dl></article>`).join("") || `<div class="empty-state"><div><span class="empty-state-icon">!</span><h2>No fixture descriptor loaded</h2><p>Availability remains unavailable rather than inferred.</p></div></div>`}</div><section class="section card"><div class="section-heading"><h2>Lifecycle vocabulary</h2><p>Installed, available, loaded, ready, and authorized are not synonyms.</p></div><div class="meta-row">${lifecycle.map((x,i) => chip(x, i < 6 ? "muted" : i < 10 ? "info" : i === 10 ? "warning" : i > 12 ? "danger" : "uncertain")).join(" ")}</div></section>`;
  }

  function errorsPage() {
    return `${pageHeader()}${state.scenario === "BL" ? notice("danger", "Backend disconnected", "Pending UI state cannot become success. Commands remain unavailable until negotiate → authenticate → fresh snapshot → ordered reconciliation completes.") : notice("warning", "A task needs attention", "The exact limit class determines the recovery. Waiting is not a universal fix.")}<div class="grid grid-2"><article class="card"><div class="card-header"><h2 class="card-title">Hardware limit</h2>${chip("HARDWARE_LIMIT", "warning")}</div><p>The capable component can run more slowly or with lower concurrency. More wall time may help.</p><button class="button">Use Background Eco</button></article><article class="card"><div class="card-header"><h2 class="card-title">Model capability limit</h2>${chip("MODEL_CAPABILITY_LIMIT", "danger")}</div><p>The available component cannot meet the quality floor. Waiting longer does not make it capable.</p><button class="button">Change approach</button></article><article class="card"><div class="card-header"><h2 class="card-title">Tool or provider limit</h2>${chip("TOOL_OR_PROVIDER_LIMIT", "warning")}</div><p>A source, account, dependency, provider, or verifier is unavailable.</p><button class="button">Review connections</button></article><article class="card"><div class="card-header"><h2 class="card-title">Policy or permission limit</h2>${chip("POLICY_OR_PERMISSION_LIMIT", "danger")}</div><p>Privacy, permission, legal, organization, or product policy blocks the action.</p><button class="button">Review policy</button></article></div><section class="section card"><h2 class="card-title">Truth language</h2><div class="meta-row" data-format="s0">${["OBSERVED","INFERRED","PENDING","EXECUTING","VERIFYING","VERIFIED","PARTIAL","UNCERTAIN","STALE","BLOCKED","UNAVAILABLE","FAILED","CANCELLED"].map((x,i)=>chip(x,i===5?"good":i===6||i===7||i===8?"warning":i>8?"danger":i<2?"uncertain":"info")).join(" ")}</div></section>`;
  }

  const renderers = { home:homePage, conversation:conversationPage, work:workPage, longwork:longWorkPage, history:historyPage, memory:memoryPage, files:filesPage, connections:connectionsPage, notifications:notificationsPage, remote:remotePage, profile:profilePage, account:accountPage, brain:brainPage, license:licensePage, privacy:privacyPage, settings:settingsPage, admin:adminPage, capabilities:capabilitiesPage, errors:errorsPage };

  // Lab-only controls. Every preview stays in this document.
  const compact = matchMedia("(max-width: 60rem)");
  const byId = id => document.getElementById(id);
  function menu(open, restore = false) {
    const drawer = byId("side-nav");
    const active = open && compact.matches;
    document.body.dataset.navOpen = String(active);
    drawer.inert = !active && compact.matches;
    document.querySelector(".main-shell").inert = active;
    byId("nav-shade").hidden = !active;
    byId("mobile-nav-toggle").setAttribute("aria-expanded", String(active));
    if (active) {
      appearance(false);
      byId("nav-close").focus();
    } else if (restore) byId("mobile-nav-toggle").focus();
  }
  function appearance(open, restore = false) {
    byId("appearance-panel").hidden = !open;
    byId("appearance-toggle").setAttribute("aria-expanded", String(open));
    if (open) document.querySelector("[data-theme-choice]").focus();
    if (restore) byId("appearance-toggle").focus();
  }
  function contain(event, box) {
    const items = Array.from(box.querySelectorAll("button:not(:disabled), input, a[href], select, textarea"))
       .filter(item => item.getClientRects().length);
    if (!items.length) return;
    const first = items[0], last = items[items.length - 1];
    if ((event.shiftKey && document.activeElement === first) || (!event.shiftKey && document.activeElement === last)) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  }
  function bindLab() {
    menu(false);
    compact.addEventListener("change", () => menu(false));
    byId("mobile-nav-toggle").onclick = () => menu(true);
    byId("nav-close").onclick = byId("nav-shade").onclick = () => menu(false, true);
    byId("appearance-toggle").onclick = () => appearance(byId("appearance-panel").hidden);
    document.addEventListener("click", event => {
      if (!event.target.closest("#appearance-panel,#appearance-toggle,[data-action='open-appearance']")) appearance(false);
    });
    document.addEventListener("keydown", event => {
      const modal = !byId("dialog").hidden;
      const nav = document.body.dataset.navOpen === "true";
      const panel = !byId("appearance-panel").hidden;
      if (event.key === "Escape") {
        if (modal) closeDialog();
        else if (nav) menu(false, true);
        else if (panel) appearance(false, true);
      }
      if (event.key === "Tab") {
        if (modal) contain(event, byId("dialog"));
        else if (nav) contain(event, byId("side-nav"));
      }
    });
    document.addEventListener("focusin", event => {
      if (!event.target.closest("#appearance-toggle,#appearance-panel")) appearance(false);
    });
  }
  function feedback(text) {
    let note = byId("lab-feedback");
    if (!note) {
      note = document.createElement("p");
      note.id = "lab-feedback";
      note.setAttribute("role", "status");
      byId("page-content").append(note);
    }
    note.textContent = text;
    note.scrollIntoView({block:"nearest"});
  }
  function refreshAction(selector) {
    render();
    const owner = document.querySelector(selector);
    if (owner && !owner.disabled) owner.focus({preventScroll:true});
    else byId("page-content").focus({preventScroll:true});
  }
  const hebrew = {
    "READY":"מוכן", "A calm view of what Deus can do now.":"סקירת הפעילות המדומה של דאוס.",
    "READY · LOCAL FIXTURE":"דוגמה מקומית", "PROTOTYPE_ONLY_SIMULATED_DATA":"אב־טיפוס עם נתוני דמה",
    "Quarterly research brief":"סקירת מחקר רבעונית", "Last checkpoint 14:32 · 4 of 7 steps":"נקודת שחזור אחרונה 14:32 · 4 מתוך 7 שלבים",
    "WAITING APPROVAL":"ממתין לאישור", "Draft sources are ready. Review the account choice before browser work.":"המקורות לטיוטה מוכנים. יש לבדוק את בחירת החשבון לפני עבודה בדפדפן.",
    "Review checkpoint":"בדיקת נקודת שחזור", "Memory & data":"זיכרון ונתונים",
    "Quota limit — not preallocated":"מכסה מרבית ללא הקצאה מראש", "Manage storage":"ניהול אחסון",
    "Safe regenerable cache can be cleared; durable content will not be silently deleted.":"אפשר לפנות מטמון שניתן לשחזר. תוכן קבוע לא יימחק ללא הודעה.",
    "Connections":"חיבורים","Appearance is not connectivity proof":"יש לאמת כל חיבור", "ATTENTION":"נדרש טיפול",
    "Calendar needs reauthentication. Email and school portal remain disconnected fixtures.":"בתרחיש זה היומן ממתין לאימות חוזר. הדואר ופורטל הלימודים מנותקים.",
    "Review connections":"בדיקת חיבורים", "Active objective":"משימה פעילה", "Waiting for you":"ממתינות לתגובה",
    "Verified completions today":"השלמות שאומתו היום", "Real remote deliveries":"משלוחים בפועל",
    "CONVERSE":"שיחה","Ask, clarify, review proposals, and follow verified outcomes.":"אפשר לשאול, לברר, לבדוק הצעות ולעקוב אחר התוצאות.",
    "Prepare the quarterly research brief and ask before using a work account.":"הכן את סקירת המחקר הרבעונית ובקש אישור לפני שימוש בחשבון העבודה.",
    "You · 14:28":"אני · 14:28","I can prepare the local outline now. Browser work needs an explicit account choice because personal, work, and school profiles are available.":"אכין את המתווה המקומי. להמשך בדפדפן דרושה בחירה בין חשבון אישי, חשבון עבודה וחשבון לימודים.",
    "INFERRED":"הערכה","NO EFFECT":"לא בוצעה פעולה","The local outline is drafted. Source verification is still pending, so the work is not complete.":"המתווה המקומי מוכן. יש לאמת את המקורות לפני השלמת העבודה.",
    "PARTIAL":"חלקי","VERIFICATION PENDING":"ממתין לאימות","Message Deus":"הודעה לדאוס",
    "WORK":"משימה","One objective, its current truth, and safe controls.":"מעקב ושליטה במשימה לדוגמה.",
    "Pause":"השהיה","Resume":"המשך","Stop":"עצירה","CURRENT OBJECTIVE":"משימה נוכחית","Prepare the quarterly research brief":"הכנת סקירת המחקר הרבעונית",
    "Workspace: Local report · Work mode: SHARED_INTERACTIVE":"סביבת עבודה מקומית · שימוש משותף",
    "4 of 7 steps":"4 מתוך 7 שלבים","Last verified milestone 14:24":"שלב אחרון אומת ב־14:24","Next: choose account":"השלב הבא הוא בחירת חשבון",
    "Workflow":"שלבי העבודה","Request":"בקשה","Captured":"נקלטה","Inspect":"בדיקה","Local context":"הקשר מקומי","Plan":"תכנון","7 bounded steps":"7 שלבים מוגדרים",
    "Permission":"הרשאה","Account choice":"בחירת חשבון","Action":"פעולה","Not started":"טרם החלה","Verify":"אימות","Independent evidence":"ראיה עצמאית",
    "Current checkpoint":"נקודת שחזור נוכחית","Safe to resume after restart":"אפשר להמשיך אחרי הפעלה מחדש בתרחיש","CHECKPOINTED":"נשמרה נקודה",
    "Objective and scope saved":"המטרה וההיקף נשמרו","No transcript-only recovery":"השחזור דורש יותר מתמליל","Local outline drafted":"המתווה המקומי הוכן",
    "Hash and workspace identity retained":"נשמרו מזהי התוכן וסביבת העבודה","Waiting for account selection":"ממתין לבחירת חשבון","No silent selection from history":"לא מתבצעת בחירה אוטומטית מההיסטוריה",
    "Now":"כעת","What happens next":"השלב הבא","Expected user action":"פעולה נדרשת","WAITING USER":"ממתין לתגובה",
    "Choose personal, work, or school context. Authentication, 2FA, and CAPTCHA remain human boundaries.":"יש לבחור סוג חשבון מדומה. הזדהות ואימות נותרים בידי המשתמש.",
    "Work Google account":"חשבון עבודה לדוגמה","School portal":"פורטל לימודים",
    "No password, OTP, cookie, or token is displayed or retained.":"הדוגמה אינה מציגה או שומרת פרטי הזדהות.",
    "Choose account":"בחירת חשבון","Which account should I use?":"באיזה חשבון להשתמש?","Personal Google account":"חשבון אישי לדוגמה",
    "History and proximity are not enough to choose silently.":"בחירת החשבון מחייבת אישור מפורש.",
    "Proposed action":"פעולה מוצעת","Open the work browser profile and inspect the calendar":"פתיחת פרופיל העבודה בדפדפן ועיון ביומן",
    "AWAITING AUTHORIZATION":"ממתין להרשאה","No action has run. Account identity is not authorization.":"טרם בוצעה פעולה. זיהוי החשבון אינו מספיק לאישור.",
    "Review & authorize":"בדיקה ואישור","Deny":"דחייה","Cancel":"ביטול","Next fixture event":"האירוע הבא","Deterministic component fixture":"תרחיש רכיב קבוע",
    "STREAMING · SIMULATED":"הזרמה מדומה","EXECUTING":"בביצוע","VERIFYING":"בבדיקה","VERIFIED":"אומת","PAUSED USER RETURNED":"מושהה","CANCELLED":"בוטל",
    "WAITING USER SELECTION":"ממתין לבחירה","Chats":"שיחות","High usage":"ניצול גבוה","Storage truth":"ניצול אחסון",
    "Temporary context":"הקשר זמני","Durable memory":"זיכרון קבוע","PROTOTYPE":"אב־טיפוס","Edit profile":"עריכת פרופיל"
  };
  function translate(root) {
    if (state.locale !== "he") return;
    const nodes = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let item;
    while ((item = nodes.nextNode())) {
      const label = item.data.trim();
      if (Object.hasOwn(hebrew, label)) item.data = item.data.replace(label, hebrew[label]);
    }
  }
  function chromeText() {
    const labels = {
      ".prototype-banner strong": ["DEUS · Simulated prototype","דאוס · הדמיה בלבד"],
      ".prototype-banner .subtitle": ["No live accounts or actions. Choose a scenario to explore.","אין חיבור לחשבונות או פעולות אמיתיות. בחרו תרחיש להתנסות."],
      ".prototype-banner a": ["Source · MPL 2.0","קוד מקור · MPL 2.0"],
      ".brand-caption": ["Local companion","עוזר מקומי"],
      ".presence-card strong": ["Example capabilities","יכולות לדוגמה"],
      ".presence-card small": ["Simulated data only","נתונים מדומים בלבד"],
      ".truth-pill": ["Simulation","הדמיה"],
      ".skip-link": ["Skip to content","דילוג לתוכן"],
      "[data-theme-choice='dark']": ["Dark","כהה"],
      "[data-theme-choice='light']": ["Light","בהיר"],
      "[data-theme-choice='contrast']": ["High contrast","ניגודיות גבוהה"],
      "#motion-toggle span": ["Reduce motion","הפחתת תנועה"],
      "label[for='text-scale']": ["Text size","גודל טקסט"]
    };
    for (const [selector,pair] of Object.entries(labels)) document.querySelector(selector).textContent = t(...pair);
    for (const [id,en,he] of [
      ["mobile-nav-toggle","Open navigation","פתיחת הניווט"],["nav-close","Close navigation","סגירת הניווט"],
      ["scenario-select","Choose a simulated scenario","בחירת תרחיש מדומה"],["appearance-toggle","Appearance settings","הגדרות תצוגה"],
      ["dialog-close","Close dialog","סגירת חלון"],["language-toggle","Switch to Hebrew","מעבר לאנגלית"]
    ]) byId(id).setAttribute("aria-label", t(en,he));
    document.querySelector(".avatar-button").setAttribute("aria-label", t("Open profile","פתיחת פרופיל"));
    const titles = byId("appearance-panel").querySelectorAll("span.field-label");
    titles[0].textContent=t("Theme","ערכת נושא");
    titles[1].textContent=t("Motion","תנועה");
  }


  function render() {
    renderNav();
    const meta = PAGE_META[state.route] || PAGE_META.home;
    document.getElementById("breadcrumb").textContent = state.locale === "he" ? meta[1] : meta[0];
    document.getElementById("page-content").innerHTML = (renderers[state.route] || homePage)();
    document.getElementById("scenario-select").value = state.scenario;
    document.getElementById("language-toggle").textContent = state.locale === "he" ? "English" : "עברית";
    document.querySelector(".avatar-button").textContent = state.locale === "he" ? "עב" : "EN";
    chromeText();
    translate(byId("page-content"));
    bindPageSpecific();
    byId("page-content").querySelectorAll("button:not([data-action]):not([data-route]):not([type='submit'])")
      .forEach(button => {
        button.disabled = true;
        button.title = t("Static example","דוגמה קבועה");
      });
  }

  function navigate(route, focus = true) {
    state.route = PAGE_META[route] ? route : "home";
    menu(false);
    render();
    if (focus) document.getElementById("page-content").focus({preventScroll:false});
    announce(`${PAGE_META[state.route][0]} opened`);
  }

  function applyScenario(id) {
    const found = SCENARIOS.find(s => s[0] === id) || SCENARIOS[0];
    state.taskState = "WAITING_APPROVAL";
    state.fixtureStep = 0;
    state.scenario = found[0];
    state.route = found[2];
    if (id === "BG" || id === "BH") setLocale("he", false);
    if (id === "BI") setTheme("contrast", false);
    if (id === "BJ") setMotion(true, false);
    if (id === "BK") setScale("200", false);
    render();
    document.getElementById("page-content").focus();
    announce(`Scenario ${found[0]}: ${found[1]}`);
  }

  function setLocale(locale, rerender = true) {
    state.locale = locale;
    document.documentElement.lang = locale === "he" ? "he" : "en";
    document.documentElement.dir = locale === "he" ? "rtl" : "ltr";
    if (rerender) render();
  }
  function setTheme(theme, rerender = true) {
    state.theme = theme;
    document.body.dataset.theme = theme;
    document.querySelectorAll("[data-theme-choice]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.themeChoice === theme)));
    if (rerender) render();
  }
  function setMotion(reduced, rerender = true) {
    state.motion = reduced ? "reduced" : "full";
    document.body.dataset.motion = state.motion;
    const btn = document.getElementById("motion-toggle");
    btn.setAttribute("aria-checked", String(reduced));
    if (rerender) render();
  }
  function setScale(scale, rerender = true) {
    state.scale = scale;
    document.body.dataset.scale = scale;
    document.getElementById("text-scale").value = scale;
    if (rerender) render();
  }

  function announce(message) { document.getElementById("announcer").textContent = message; }

  function openDialog(html) {
    state.lastFocus = document.activeElement;
    const dialog = document.getElementById("dialog");
    document.getElementById("dialog-content").innerHTML = html;
    translate(byId("dialog-content"));
    document.querySelector(".app-shell").inert = true;
    document.getElementById("modal-backdrop").hidden = false;
    dialog.hidden = false;
    document.body.style.overflow = "hidden";
    document.getElementById("dialog-close").focus();
  }
  function closeDialog() {
    document.getElementById("dialog").hidden = true;
    document.querySelector(".app-shell").inert = false;
    document.getElementById("modal-backdrop").hidden = true;
    document.body.style.overflow = "";
    if (state.lastFocus && document.contains(state.lastFocus)) state.lastFocus.focus();
  }
  function openAccountDialog() {
    openDialog(`<p class="eyebrow">WAITING USER SELECTION</p><h2 id="dialog-title">Which account should I use?</h2><p>History and proximity are not enough to choose silently.</p><div class="list"><button class="list-row" type="button" data-action="account-picked"><span class="list-icon">P</span><span class="list-copy"><strong>Personal Google account</strong><small class="ltr-isolate">demo-personal · Personal browser profile</small></span><span>›</span></button><button class="list-row" type="button" data-action="account-picked"><span class="list-icon">W</span><span class="list-copy"><strong>Work Google account</strong><small class="ltr-isolate">demo-work · Work profile · Example Org</small></span><span>›</span></button><button class="list-row" type="button" data-action="account-picked"><span class="list-icon">S</span><span class="list-copy"><strong>School portal</strong><small class="ltr-isolate">demo-student · No browser binding</small></span><span>›</span></button></div><p class="card-subtitle">No password, OTP, cookie, or token is displayed or retained.</p>`);
  }
  function openFileDialog(file, physical) {
    openDialog(physical ? `<p class="eyebrow">PROTECTED EFFECT · NOT IMPLEMENTED</p><h2 id="dialog-title">Delete “${esc(file)}” from this computer?</h2><p>This would remove the physical file later through the protected filesystem owner. Forgetting its Deus record is not enough.</p>${notice("danger", "Separate destructive action", "Exact path, permission, target identity, and independent deletion verification are required. Task 4 cannot perform it.")}<div class="inline-actions"><button class="button danger" type="button" disabled>Delete from computer — unavailable</button><button class="button" type="button" data-action="close-dialog">Cancel</button></div>` : `<p class="eyebrow">MEMORY RECORD ONLY</p><h2 id="dialog-title">Forget “${esc(file)}” from Deus?</h2><p>The physical file stays on this computer. Deus would remove only its remembered reference and related product record.</p><div class="inline-actions"><button class="button primary" type="button" data-action="confirm-forget">Forget reference</button><button class="button" type="button" data-action="close-dialog">Cancel</button></div>`);
  }

  function bindPageSpecific() {
    const search = document.getElementById("chat-search");
    if (search) search.addEventListener("input", () => {
      const q = search.value.toLocaleLowerCase();
      document.querySelectorAll("[data-chat-title]").forEach(row => { row.hidden = !row.dataset.chatTitle.toLocaleLowerCase().includes(q); });
    });
  }

  function handleAction(target) {
    const action = target.closest("[data-action]")?.dataset.action;
    if (!action) return false;
    if (action === "clear-chat") {
      byId("message-input").value = "";
      byId("message-input").focus();
    } else if (action === "choose-account") openAccountDialog();
    else if (action === "forget-file") openFileDialog(target.closest("[data-file]").dataset.file, false);
    else if (action === "delete-file") openFileDialog(target.closest("[data-file]").dataset.file, true);
    else if (action === "account-picked") {
      closeDialog();
      if (state.route === "work") applyScenario("G");
      else feedback(t("Sample account selected. No sign-in occurs.", "נבחר חשבון דמה. אין התחברות בפועל."));
    }
    else if (["close-dialog","confirm-forget"].includes(action)) { closeDialog(); announce("Dialog closed"); }
    else if (action === "next-fixture") {
      if (state.fixtureStep === 3) { applyScenario("E"); return true; }
      state.fixtureStep += 1;
      refreshAction('[data-action="next-fixture"]');
      announce(t("Simulated event ", "אירוע מדומה ") + (state.fixtureStep + 1));
    }
    else if (action === "cancel-fixture") { state.taskState = "CANCELLED"; state.scenario = "C"; navigate("work"); }
    else if (action === "pause-task") {
      state.taskState = state.taskState === "PAUSED_USER_RETURNED" ? "WAITING_APPROVAL" : "PAUSED_USER_RETURNED";
      refreshAction('[data-action="pause-task"]');
      announce(state.taskState === "PAUSED_USER_RETURNED" ? t("Task paused","המשימה הושהתה") : t("Task resumed","המשימה חודשה"));
    }
    else if (action === "stop-task") {
      state.taskState = "CANCELLED";
      refreshAction("#page-content");
      announce(t("Sample task stopped","המשימה המדומה נעצרה"));
    }
    else if (action === "start-tour") applyScenario("D");
    else if (action === "start-over") applyScenario("C");
    else if (action === "next-task-state") applyScenario(state.scenario === "G" ? "H" : "I");
    else if (action === "select-mode") { announce(`${target.closest("[data-mode]").dataset.mode} preview selected; authority and safety unchanged`); }
    else if (action === "authorize-proposal") { state.taskState = "WAITING_APPROVAL"; state.scenario = "F"; navigate("work"); }
    else if (action === "deny-proposal") { state.taskState = "CANCELLED"; state.scenario = "C"; navigate("work"); }
    else if (action === "open-appearance") appearance(true);
    else if (action === "composer") {
      feedback(t("Scripted example only. Nothing was sent. Choose D to step through an example.", "דוגמה קבועה בלבד. לא נשלח דבר. עברו לתרחיש D כדי לעבור בין השלבים."));
    }
    return true;
  }

  function init() {
    const scenarioSelect = document.getElementById("scenario-select");
    scenarioSelect.innerHTML = SCENARIOS.map(s => `<option value="${s[0]}">${s[0]} · ${s[1]}</option>`).join("");
    scenarioSelect.addEventListener("change", e => applyScenario(e.target.value));
    document.getElementById("language-toggle").addEventListener("click", () => setLocale(state.locale === "he" ? "en" : "he"));
    document.querySelectorAll("[data-theme-choice]").forEach(b => b.addEventListener("click", () => setTheme(b.dataset.themeChoice)));
    document.getElementById("motion-toggle").addEventListener("click", e => setMotion(e.currentTarget.getAttribute("aria-checked") !== "true"));
    document.getElementById("text-scale").addEventListener("change", e => setScale(e.target.value));
    bindLab();
    document.getElementById("dialog-close").addEventListener("click", closeDialog);
    document.getElementById("modal-backdrop").addEventListener("click", closeDialog);
    document.addEventListener("click", e => {
      const routeTarget = e.target.closest("[data-route]");
      if (routeTarget) { navigate(routeTarget.dataset.route); return; }
      if (!e.target.closest(".composer")) handleAction(e.target);
    });
    document.addEventListener("submit", e => { if (e.target.matches('[data-action="composer"]')) { e.preventDefault(); handleAction(e.target); } });
    document.addEventListener("visibilitychange", () => { document.body.dataset.hidden = String(document.hidden); announce(document.hidden ? "Prototype hidden; decorative resource hints disabled" : "Prototype visible"); });
    render();
  }

  init();
})();

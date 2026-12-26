// SPDX-License-Identifier: MPL-2.0
"use strict";

// All inputs are fictional. The only writable value is the minimum running time.
const $ = id => document.getElementById(id);
const text = (id, value) => { $(id).textContent = value; };
function node(tag, value) {
  const element = document.createElement(tag);
  element.textContent = value;
  return element;
}
let hebrew = false;
const t = (en, he) => hebrew ? he : en;
const records = [
  { name: "R1", data: [14, 64, 96, 180] },
  { name: "R2", data: [10, 32, 192, 155] }
];
const units = ["h", "GB", "kHz", "g"];
const names = () => [
  t("Battery life", "זמן סוללה"), t("Storage", "אחסון"),
  t("Sample rate", "קצב דגימה"), t("Mass", "מסה")
];
const documents = () => [
  t("[A] Field brief", "[A] דרישות שטח"), t("[B] R1 data sheet", "[B] מפרט R1"),
  t("[C] R2 data sheet", "[C] מפרט R2")
];
let hours = 12;
function compare(thresholds) {
  const choices = records.map(({name, data}) => {
    const passes = data.map((value, i) => i === 3 ? value <= thresholds[i] : value >= thresholds[i]);
    return {name, data, passes};
  });
  const eligible = choices.filter(row => row.passes.every(Boolean));
  eligible.sort((a,b) => a.data[3] - b.data[3]);
  return {choices, thresholds, eligible};
}

function drawTable() {
  const thresholds = [hours,32,96,200];
  const labels = names();
  const papers = documents().map((label,index) => {
    const paper = document.createElement("article");
    paper.append(node("h3", label));
    const data = index ? records[index-1].data : thresholds;
    data.forEach((amount,i) => {
      const prefix = index ? "" : i === 3 ? t("Max. ","עד ") : t("Min. ","לפחות ");
      const line = node("p", labels[i]+" · "+prefix);
      const value = node("bdi", amount+" "+units[i]);
      value.dir = "ltr";
      line.append(value);
      paper.append(line);
    });
    return paper;
  });
  $("papers").replaceChildren(...papers);
  if (step < 2) {
    $("grid").replaceChildren();
    ["result","findings","references"].forEach(id => text(id,""));
    return;
  }
  const { choices, eligible } = compare(thresholds);
  const minimum = t("Min.", "לפחות"), maximum = t("Max.", "עד");
  const table = document.createElement("table");
  const head = table.createTHead().insertRow(), body = table.createTBody();
  const headings = [t("Measure", "מדד"), t("Limit [A]", "סף [A]"), "R1 [B]", "R2 [C]"];
  const rows = [headings];
  headings.forEach((label,i) => {
    const th = node("th", label);
    th.scope = "col";
    if (i >= 2) th.dir = "ltr";
    head.append(th);
  });
  names().forEach((label, i) => {
    const row = body.insertRow();
    const title = node("th", label);
    title.scope = "row";
    row.append(title);
    const limit = (i === 3 ? maximum : minimum) + " " + thresholds[i] + " " + units[i];
    row.append(node("td",limit));
    const values = [label, limit];
    choices.forEach(({data, passes}) => {
      const value = data[i]+" "+units[i];
      const status = passes[i] ? t("Pass","תקין") : t("Short","חסר");
      const cell = node("td", "");
      const amount = node("bdi",value);
      amount.dir = "ltr";
      cell.append(amount,node("small",status));
      if (!passes[i]) cell.className = "miss";
      row.append(cell);
      values.push(value+" ("+status+")");
    });
    rows.push(values);
  });
  $("grid").replaceChildren(table);
  const chosen = eligible[0]?.name;
  text("result", chosen ? t("Choose "+chosen, "הבחירה המומלצת היא "+chosen)
    : t("Neither recorder qualifies","שני המקליטים אינם מתאימים"));
  const findings = eligible.length === 2
    ? t("Both meet all four limits. R2 weighs 25 g less than R1.",
        "שני המכשירים עומדים בכל ארבע הדרישות. משקל R2 נמוך ב־25 גרם.")
    : choices.map(({name,data,passes}) => passes.every(Boolean)
      ? t(name+" meets all four limits.",name+" עומד בכל ארבע הדרישות.")
      : t(name+" falls short by "+(hours-data[0])+" h of battery life.",
          "למכשיר "+name+" חסרות "+(hours-data[0])+" שעות סוללה.")).join(" ");
  text("findings", findings);
  text("references", t("Sources · ", "מקורות · ")+documents().join(" / "));
  return rows;
}

function download() {
  const rows = drawTable();
  const summary = [$("reportTitle").textContent, $("context").textContent, "",
    $("result").textContent, $("findings").textContent, "",
    ...rows.map(cells => cells.join("\t")), "", $("references").textContent,
    $("sourceLine").textContent].join("\r\n");
  const a = document.createElement("a");
  const url = URL.createObjectURL(new Blob(["\ufeff",summary],{type:"text/plain;charset=utf-8"}));
  a.download = "DEUS-"+hours+"h-"+t("en","he")+".txt";
  a.href = url;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 20000);
}

// Native capture sheets. Each has 14 columns × 10 rows at 20 samples/s.
const frames = {};
const motionQuery = matchMedia("(prefers-reduced-motion: reduce)");
let moving = !motionQuery.matches;
let phase = 0;
let frame = 0;
let timer;
function drawEye() {
  const image = frames[phase];
  if (!image?.naturalWidth) return;
  const ctx = $("eye").getContext("2d");
  const i = moving ? frame : 0;
  ctx.clearRect(0,0,224,224);
  ctx.drawImage(image,i%14*224,Math.floor(i/14)*224,224,224,0,0,224,224);
}
function eyeMotion() {
  clearInterval(timer);
  text("motion", moving ? t("Pause eye","עצירת העין") : t("Animate eye","הנעת העין"));
  drawEye();
  if (moving && !document.hidden && !$("documents").open) {
    timer = setInterval(() => { frame = (frame+1)%140; drawEye(); },50);
  }
}
for (const i of [0,1,3]) {
  const image = frames[i] = new Image();
  image.onload = drawEye;
  image.src = "phase"+i+".webp";
}
motionQuery.addEventListener("change", e => { moving = !e.matches; eyeMotion(); });
$("motion").onclick = () => { moving = !moving; eyeMotion(); };
document.addEventListener("visibilitychange", eyeMotion);

// The browser's demonstration clock is separate from the Python policy samples.
// Recovery is the two-observation gaming guard replay, even when manually selected.
const cases = snapshot.cases;
let mode, automatic, status, paused, step, work, hold, checkpoint, recovered;
let stamp = performance.now();
function init(state = "ready") {
  mode = "normal"; automatic = true; status = state; paused = false;
  step = work = hold = 0; checkpoint = null; recovered = false;
  stamp = performance.now();
}
function modeChange(key) {
  mode = key;
  hold = 0;
  if (status === "running" && blocked()) checkpoint = step;
  if (status === "running" && !blocked() && checkpoint !== null) recovered = true;
}
function blocked() { return cases[mode].order.length === 0 || cases[mode].guard === "RECOVERY"; }
function tick() {
  const now = performance.now();
  const dt = Math.min(500, now - stamp);
  stamp = now;
  if (status !== "running" || paused || $("documents").open) return;
  if (blocked()) {
    hold += dt;
    if (mode === "gaming" && automatic && hold >= 6000) {
      modeChange("recovery");
      render();
    } else if (mode === "recovery" && hold >= 4000 && cases.recovery.second_guard === "NORMAL") {
      modeChange("normal");
      render();
    }
    return;
  }
  work += dt;
  const duration = cases[mode].admission === "RUN_REDUCED" ? 6000 : [8000,4000,4000,5000][step];
  if (step === 0 && work >= 4000 && work - dt < 4000) render();
  if (work < duration) return;
  ++step;
  work = 0;
  if (step === 4) {
    status = "done";
  } else if (automatic) {
    modeChange(["normal","gaming","memory","normal"][step]);
  }
  const transferFocus = status === "done" && ["pause","cancel"].includes(document.activeElement.id);
  render();
  if (transferFocus) $("view").focus({preventScroll:true});
}
function choose(key) {
  automatic = false;
  modeChange(key);
  render();
}
Object.keys(cases).forEach(key => { $(key).onclick = () => choose(key); });
$("auto").onclick = () => {
  automatic = true;
  modeChange(status === "running" && blocked() ? "recovery" : "normal");
  render();
};
$("start").onclick = () => {
  status = "running"; paused = false; step = work = 0; recovered = false; checkpoint = null;
  modeChange(mode);
  stamp = performance.now();
  render();
  $("pause").focus({preventScroll:true});
};
$("pause").onclick = () => { paused = !paused; render(); };
$("cancel").onclick = () => { init("cancelled"); render(); $("start").focus(); };
$("reset").onclick = () => { hours = 12; init(); render(); $("start").focus(); };
$("view").onclick = () => {
  $("report").focus({preventScroll:true});
  $("report").scrollIntoView({block:"start"});
};
$("download").onclick = download;
$("lang").onclick = () => { hebrew = !hebrew; render(); };
$("sources").onclick = $("reopen").onclick = () => {
  $("hours").value = hours;
  text("error","");
  $("hours").removeAttribute("aria-invalid");
  $("documents").showModal();
  eyeMotion();
};
$("documents").onclose = eyeMotion;
$("close").onclick = () => $("documents").close();
$("hours").onkeydown = e => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); $("apply").click(); } };
$("apply").onclick = () => {
  const value = $("hours").value.trim();
  if (!/^(?:[1-9]|1[0-9]|2[0-4])$/.test(value)) {
    text("error",t("Use a whole number from 1 to 24.","יש להזין מספר שלם בין 1 ל־24."));
    $("hours").setAttribute("aria-invalid","true");
    $("hours").focus();
    return;
  }
  hours = Number(value);
  $("documents").close();
  init();
  render();
  $("start").focus();
};
function render() {
  document.documentElement.lang = t("en","he");
  document.documentElement.dir = t("ltr","rtl");
  document.title = t("DEUS · Background document review","DEUS · השוואת מסמכים ברקע");
  const running = status === "running", done = status === "done";
  const waiting = running && blocked();
  const sample = cases[mode];
  const free = running && !waiting && !paused;
  document.body.dataset.hold = paused || waiting;
  phase = free ? 1 : running ? 3 : 0;
  eyeMotion();
  $("lang").lang = t("he","en");
  text("lang",t("עברית","English"));
  text("project",t("Project overview","עמוד הפרויקט"));
  text("notice",t("Interactive demo · Synthetic data · Recorded Python decisions",
    "הדגמה אינטראקטיבית · נתונים בדויים · החלטות שהוקלטו בהרצת Python"));
  text("title",t("Compare field recorders","השוואת מקליטי שטח"));
  text("ask",t("Compare both data sheets against the "+hours+" h field brief. Prepare a report in the background and keep my computer responsive.",
    "השווה את שני המפרטים לדרישות השטח, כולל "+hours+" שעות סוללה. הכן דוח ברקע בלי להפריע לעבודה שלי."));
  text("start", done || status === "cancelled" ? t("Run again","הפעלה חוזרת") : t("Start review","התחלת ההשוואה"));
  text("pause",paused ? t("Resume","המשך") : t("Pause","השהיה"));
  text("cancel",t("Cancel","ביטול"));
  text("reset",t("Reset","איפוס"));
  text("sources",t("3 source documents","3 מסמכי מקור"));
  text("view",t("View report","הצגת הדוח"));
  $("start").hidden = running;
  $("cancel").hidden = $("pause").hidden = !running;
  $("view").hidden = $("report").hidden = !done;
  $("reset").hidden = status === "ready" && hours === 12 && automatic;

  drawTable();
  const state = paused ? t("Playback paused","ההדגמה מושהית")
    : waiting ? t("Work on hold","העבודה בהמתנה")
    : free ? t("Working in the background","עבודה ברקע")
    : done ? t("Report ready","הדוח מוכן")
    : status === "cancelled" ? t("Cancelled · Progress cleared","המשימה בוטלה · ההתקדמות נמחקה")
    : t("Ready to start","מוכן להתחלה");
  text("state",state);
  const labels = {
    read:t("Read sources","קריאת המקורות"),compare:t("Compare limits","השוואה לספים"),
    review:t("Check findings","בדיקת הממצאים"),report:t("Write report","כתיבת הדוח")
  };
  const titles = [
    work < 4000 ? t("Planning the four steps","תכנון ארבעת השלבים") : t("Reading the brief and both data sheets","קריאת הדרישות ושני המפרטים"),
    t("Comparing the four limits","השוואה לארבעת הספים"),
    t("Checking battery life and mass","בדיקת זמן הסוללה והמסה"),
    t("Preparing the comparison table","הכנת טבלת ההשוואה")
  ];
  text("workTitle",done ? t("Comparison complete","ההשוואה הושלמה")
    : paused ? state : waiting ? t("Holding the next step","השלב הבא בהמתנה")
    : running ? titles[step] : t("Background task","משימת רקע"));
  text("count", t("Background priority","עדיפות רקע")+" · "+t(step+" / 4",step+" מתוך 4"));
  [...$("plan").children].forEach((item,i) => {
    item.textContent = (i < step ? "✓ " : (i+1)+" · ") + labels[cases.normal.order[i]];
    item.className = i < step ? "finished" : running && i === step ? "active" : "";
    if (running && i === step) item.setAttribute("aria-current","step");
    else item.removeAttribute("aria-current");
  });
  const point = checkpoint === 0 ? t("At the start","בתחילת המשימה")
    : t("Saved after step ","נשמר אחרי שלב ")+checkpoint;
  const rest = automatic ? t("The demo continues automatically.","ההדגמה תמשיך אוטומטית.")
    : t("Choose Recovery to continue.","להמשך יש לבחור בהתאוששות.");
  text("continuity", done ? $("result").textContent+" · "+$("findings").textContent
    : paused ? t("Your place is kept. Resume to continue the demo.","המיקום נשמר. לחצו על המשך כדי לחזור להדגמה.")
    : waiting ? point+" · "+(mode === "recovery" ? t("Checking for stable load.","בדיקת יציבות העומס.") : rest)
    : step >= 2 ? $("findings").textContent
    : recovered ? t("Resumed without repeating completed steps.","העבודה חודשה בלי לחזור על שלבים שהושלמו.")
    : free && work < 4000 ? t("The scheduler puts reading before comparison and checks before writing.","המתזמן מציב את הקריאה לפני ההשוואה ואת הבדיקה לפני הכתיבה.")
    : free ? t("Reading the brief and the R1 and R2 sheets. Each value keeps its source.","השוואה לפי כללים שומרת על הקשר בין כל נתון למקור שלו.")
    : t("Run the automatic tour or choose a load below. Try changing the brief to 10 h.",
        "אפשר להפעיל את התרחיש האוטומטי או לבחור עומס. נסו לשנות את הדרישה במסמכי המקור ל־10 שעות."));

  text("conditionsTitle",t("Simulated computer load","עומס מחשב מדומה"));
  text("auto",automatic ? t("Automatic","אוטומטי") : t("Restore automatic","חזרה לאוטומטי"));
  $("auto").setAttribute("aria-pressed",automatic);
  const presets = {
    normal:t("Normal","רגיל"), gaming:t("Gaming","משחק"),
    memory:t("Memory pressure","עומס זיכרון"), thermal:t("Thermal pressure","עומס תרמי"),
    critical:t("Critical","קריטי"), recovery:t("Recovery","התאוששות")
  };
  for (const key in presets) {
    text(key,presets[key]);
    $(key).setAttribute("aria-pressed",key === mode);
  }
  const explanations = {
    normal:t("The batch fits the current budget.","המשימה מתאימה לתקציב המשאבים הנוכחי."),
    gaming:t("A game needs the GPU. The scheduler queues the next heavy step.",
      "המשחק זקוק למעבד הגרפי. המתזמן מכניס את השלב הכבד הבא לתור."),
    memory:t("RAM use is high. A smaller batch can still run.",
      "ניצול הזיכרון גבוה. אפשר להמשיך במנות קטנות יותר."),
    thermal:t("High temperature prevents new work until the system cools.",
      "הטמפרטורה גבוהה. התחלת עבודה נוספת מושהית עד להתקררות."),
    critical:t("Memory and temperature exceed critical thresholds. Wait for headroom.",
      "ניצול הזיכרון והטמפרטורה מעל לספים הקריטיים. נדרשת הקלה בעומס."),
    recovery:t("Capacity is back. The gaming policy waits for a second stable reading.",
      "המשאבים התפנו. מדיניות המשחק דורשת עוד מדידה יציבה.")
  };
  const decisions = {
    RUN_FULL:t("Run at full pace","עבודה בקצב מלא"),
    QUEUE:t("Queue the next step","העברת השלב הבא לתור"),
    RUN_REDUCED:t("Reduce the workload","צמצום העומס"),
    REJECT_TEMPORARILY:t("Hold new work","השהיית עבודה חדשה")
  };
  const decision = sample.guard === "RECOVERY" ? t("Wait for stability","המתנה ליציבות") : decisions[sample.admission];
  text("decision",decision+" · "+t("Worker limit ","מכסת תהליכים ")+sample.workers);
  text("reason",explanations[mode]);
  const metrics = document.querySelector(".metrics");
  metrics.replaceChildren();
  for (const [label,value,unit] of [["CPU",sample.cpu,"%"],["GPU",sample.gpu,"%"],["RAM",sample.ram,"%"],[t("Temp.","חום"),sample.celsius,"°C"]]) {
    const box = document.createElement("div");
    const bar = document.createElement("meter");
    bar.setAttribute("aria-hidden","true");
    bar.max = 100;
    bar.value = value;
    box.append(node("span",label),node("b",value+unit),bar);
    metrics.append(box);
  }
  text("sourceLine",t("Simulated task and hardware · Local comparison in this tab · Recorded native Eye · No live model",
    "המשימה והחומרה מדומות · ההשוואה מחושבת בלשונית · העין צולמה מהרכיב המקורי · אין מודל פעיל"));
  text("inputTitle",t("Three fictional documents","שלושה מסמכים בדויים"));
  text("context",t("For a field recording session, choose the lightest recorder that meets every limit. All values refer to the same recording conditions. Synthetic data.",
    "להקלטה בשטח יש לבחור במכשיר הקל ביותר שעומד בכל הספים. כל הערכים מתייחסים לאותם תנאי הקלטה. הנתונים בדויים."));
  text("close",t("Close","סגירה"));
  text("target",t("Change the minimum battery life (hours)","שינוי זמן הסוללה המזערי בשעות"));
  text("range", t("Enter 1–24 whole hours. Applying the change clears the current task and restores the automatic tour.",
    "הזינו 1 עד 24 שעות שלמות. החלת השינוי מאפסת את המשימה ומחזירה את התרחיש האוטומטי."));
  text("apply",t("Apply and reset","החלה ואיפוס"));
  text("reportTitle",t("Field recorder comparison","דוח השוואת מקליטי שטח"));
  text("download",t("Download report (.txt)","הורדת דוח טקסט"));
  text("reopen",t("Inspect sources","עיון במקורות"));
  document.querySelector("summary").textContent = t("Engineering notes and known limitations","הערות הנדסיות ומגבלות מוכרות");
  text("adapter",t("This browser adaptation pairs recordings from the November DEUS Personal Eye with saved Python decisions. The lab supplies synthetic temperature and load, previews dependencies and tests a pause after step one. The tour illustrates timing and progress in memory. Each preset replays a separate sample. Recovery follows a gaming sample. Reloading clears the task.",
    "התאמת הדפדפן משלבת הקלטות של העין מגרסת נובמבר של DEUS Personal והחלטות שנשמרו מהרצת Python. המעבדה מספקת חום ועומס מדומים, בודקת תלויות והשהיה אחרי שלב אחד. התזמון וההתקדמות מומחשים בזיכרון הלשונית. כל מצב מציג דגימה נפרדת. ההתאוששות נבדקה לאחר משחק. רענון מאפס את המשימה."));
  const trace = snapshot.checkpoint;
  text("technical",[sample.state,sample.priority,sample.admission,sample.guard+(sample.second_guard ? " → "+sample.second_guard : ""),
    sample.reason,"Pause test · step "+trace.steps+" · "+trace.paused+" → "+trace.resumed+" · same checkpoint = "+trace.same_checkpoint].join(" / "));
  text("limits",t("A separate test returns QUEUE from admission while feedback still says RUN. The tour follows admission and scheduler output. Another test allows model reduction before the critical check. This workload requests no model.",
    "במקרה נפרד מנגנון הקבלה מורה על המתנה בתור (QUEUE) והמשוב עדיין מורה על ביצוע (RUN). ההדגמה פועלת לפי הקבלה והמתזמן. בבדיקה נוספת הקטנת מודל קודמת לבדיקת סף קריטי. משימה זו אינה דורשת מודל."));
  text("history", t("A November desktop trial used local Qwen to summarize a document and verified the saved output by reopening it. The three-document exercise here is a new example. The desktop assistant is under reconstruction.",
    "בניסוי שולחני בנובמבר מודל Qwen מקומי סיכם מסמך. התוצר נפתח מחדש לאימות לאחר שמירה. תרחיש שלושת המסמכים כאן הוא דוגמה חדשה. העוזר השולחני נמצא בשיקום."));
  text("issues",t("Reproduce all four open issues","שחזור ארבע הסוגיות הפתוחות"));
  text("code",t("Source code · MPL 2.0","קוד מקור · MPL 2.0"));
  text("media",t("Eye captures and presentation rights","זכויות בצילומי העין ובתצוגה"));
}

init();
render();
setInterval(tick,100);

/* The first set-up: from an empty CloseDesk to the first useful page. One screen, up to three short steps (your mail,
   your calendar, the local model), one of them open at a time. Drawn here for both views: the workspace (main.js) and
   the classic first page (templates/empty.html).

   A step is never ticked by hand. What is there is looked at again every few seconds (/api/setup, and /api/setup/outlook
   and /api/setup/model where CloseDesk has them), so a step finishes by itself however it came about. What was answered
   is kept by CloseDesk (first_setup.py), so nothing is asked twice. Today opens by itself once every step is answered
   and the first email is in. */

import { h, icon, plural, replace } from "./dom.js";
import { getJSON, postJSON } from "./api.js";
import { A_FOLDER, SAVE_FIRST, readable, setUpTakes } from "./drop_mail.js";

const LOOK_MS = 1500; // while something is under way
const QUIET_MS = 3000;
const HIDDEN_MS = 15000;
const MAX_BYTES = 200e6; // as mail_drop.MAX_ONE
const GOING_MS = 2000; // how long "Opening Today" shows, so that the page doesn't change under a hand
const MODEL_WAIT_MS = 600; // how long the page waits to hear how the model stands
const MODEL_BUSY = ["starting", "downloading", "loading"];
// The stages of a run that bring mail in; after them it is read more closely, and Today has it already.
const BRINGS_MAIL = ["starting", "updating", "waiting", "outlook", "importing"];

/** Where each step stands: [{ id, state }], state one of "done", "agreed" (yes was said, and nothing has come of it yet),
    "busy" (goes on by itself), "later" ("Not now") and "open". A step that can't be taken on this computer isn't listed. ``again``: one put off, opened again just now. */
export function stepsOf({ setup, outlook, model }, again = "") {
  const steps = [];
  const running = setup.job.state === "running";
  // (No classic Outlook here any more, say: mail comes in as files, and the ways to add them are shown.)
  const broken = ["blocked", "failed"].includes(outlook.state) || Boolean(outlook.action && outlook.action.id === "drop");
  const on = outlook.mail.on;
  steps.push({ id: "mail", state: setup.own ? (running && BRINGS_MAIL.includes(setup.job.stage) ? "busy" : "done") : on && !broken ? "busy" : "open" });
  // Someone who adds saved emails instead of connecting Outlook isn't asked for its calendar.
  if ((on && !(outlook.action && outlook.action.id === "drop")) || (canConnect(outlook) && !setup.own))
    steps.push({ id: "calendar", state: outlook.calendar.on ? (outlook.calendar.read === false ? "agreed" : "done") : setup.answers.calendar === "later" && again !== "calendar" ? "later" : "open" });
  if (model.state !== "off")
    // (A download with a button to go on with it is paused: a question again.)
    steps.push({ id: "model", state: model.state === "ready" || (model.state === "elsewhere" && model.model) ? "done" : MODEL_BUSY.includes(model.state) && !(model.action && model.action.id === "download") ? "busy" : setup.answers.model === "later" && again !== "model" ? "later" : "open" });
  return steps;
}

/** Outlook on this computer can be connected with a yes. */
export const canConnect = (outlook) => Boolean(!outlook.mail.on && outlook.action && ["needs_yes", "closed"].includes(outlook.state));

/** "About 2 minutes left", from how fast it went since ``from`` ({ done, at }); "" while that can't be told yet. */
export function timeLeft(from, done, total, now) {
  const read = done - from.done;
  const took = now - from.at;
  if (read < 5 || took < 4000 || done >= total) return "";
  const minutes = ((total - done) * (took / read)) / 60000;
  return minutes < 1 ? "Less than a minute left." : `About ${plural(Math.round(minutes), "minute")} left.`;
}

/**
 * ctx: home, the address of Today; settings, the one of Settings; title, the page's own heading or null where the page
 * has one; go(url); sample(button), which loads the sample mailbox and shows it, or sampleForm, the page's own button for it; job(job), told about a run started here;
 * notRead(rows) → what to show for mail that couldn't be read, or null; looked(setup, { outlook, model }), told of each look (optional);
 * model, the chat's look at the local model (model_state.js: ask, told), so that the chat and this page ask once and say the same (optional).
 * Returns { node, start(), stop() }.
 */
export function createSetup(ctx) {
  const parts = h("ol", { class: "su-steps" });
  const before = h("div", { class: "su-before" });
  const end = h("div", { class: "su-end" });
  const node = h("div", { class: "setup" }, ctx.title ? h("h1", { class: "page-title" }, ctx.title) : null,
    h("p", { class: "su-lede" }, "CloseDesk turns your inbox into one short page each morning: what needs you, what is worth knowing, and what is filed. Your mail stays on this computer."), before, parts, end);
  let now = null; // { setup, outlook, model } as last looked at
  let timer = 0;
  let live = false;
  let asking = 0;
  let again = ""; // a step put off, or finished, that was opened again
  let doing = ""; // what was pressed and isn't answered yet: its button says so
  let current = ""; // the step that is open
  let finished = null; // whether all was answered when this page opened: it doesn't move on by itself until something is pressed
  let from = null; // where the count stood when it was first seen, to say how long is left
  let adding = null; // files being added: { done, total }
  let late = false; // emails were added while others were being read: theirs is the next reading
  let lot = []; // those files
  let letGo = () => {}; // of the files dropped on the page
  let opening = false; // LM Studio was opened from here: with no model in it, its download is the next question
  let leaving = 0; // since when all is answered: Today opens after a moment
  const absent = new Set(); // addresses this CloseDesk doesn't have
  const said = {}; // by step: { text, tone }, what the last press came to
  const seen = { mark: "", read: "" }; // the emails in the drop folder at the last look, and when they were last read

  /* ---------- Looking ---------- */

  async function part(name, setup, otherwise) {
    const address = `/api/setup/${name}`;
    if (!(setup.has || []).includes(name)) absent.add(address);
    if (absent.has(address)) return otherwise;
    try {
      return await getJSON(address);
    } catch (error) {
      if (error.status === 404) absent.add(address);
      return otherwise;
    }
  }

  let modelNow = null; // how the model stood when last heard
  let modelAsked = null; // the question about it that is on its way
  /** LM Studio can take seconds to say how it is, and the mail's step doesn't wait for it: what is known counts until then. */
  function modelPart(setup) {
    if (!modelAsked) {
      const chats = ctx.model && (setup.has || []).includes("model");
      const mine = (chats ? ctx.model.ask() : part("model", setup, null)).then((model) => {
        if (modelAsked !== mine) return modelNow; // asked before a press: it says nothing any more
        modelAsked = null;
        return (modelNow = model);
      });
      modelAsked = mine;
    }
    return Promise.race([modelAsked, new Promise((done) => setTimeout(done, MODEL_WAIT_MS))]).then((model) => model || modelNow || setup.model);
  }

  async function look() {
    clearTimeout(timer);
    if (!live) return;
    const mine = ++asking;
    try {
      const setup = await getJSON("/api/setup");
      const [outlook, model] = await Promise.all([part("outlook", setup, setup.outlook), modelPart(setup)]);
      if (!live || mine !== asking) return;
      if (!node.isConnected) return stop(); // another page is shown in its place
      now = { setup, outlook, model };
      delete said.all;
      if (ctx.looked) ctx.looked(setup, { outlook, model });
      draw();
      if (leave()) return;
      await readDropped();
    } catch (error) {
      if (!live || mine !== asking) return;
      said.all = { text: error.message, tone: "error" };
      if (now) draw();
      else replace(end, h("p", { class: "su-said error", role: "status" }, error.message));
    }
    if (!live || mine !== asking) return;
    const busy = now && (now.setup.job.state === "running" || stepsOf(now, again).some((step) => step.state === "busy"));
    timer = setTimeout(look, document.hidden ? HIDDEN_MS : busy ? LOOK_MS : QUIET_MS);
  }

  /** Everything is answered and there is mail to show: Today, once. */
  function leave() {
    const { waiting, waiting_mark: mark, job } = now.setup;
    if (!waiting || mark === seen.read) late = false;
    // Emails still to be read are read first: on Today nothing would do it.
    const unread = waiting && mark !== seen.read && (late || job.state !== "running");
    opening = opening && now.model.state === "starting";
    const all = Boolean(now.setup.own) && !unread && !opening && stepsOf(now, again).every((step) => step.state !== "open");
    if (finished === null) finished = all;
    // What went wrong (an email that wasn't added, say) stays to be read: Open Today is there.
    if (!all || finished || doing || adding || (said.mail && said.mail.tone === "error") || node.querySelector(".su-more[open]")) {
      leaving = 0;
      return false;
    }
    if (!leaving) {
      leaving = Date.now();
      draw(); // says so first
    }
    if (Date.now() - leaving < GOING_MS) return false;
    leaving = 0;
    stop();
    ctx.go(ctx.home);
    return true;
  }

  /** Emails put into the drop folder are read without being asked, once they stand still (none is still being copied in). */
  async function readDropped() {
    const { waiting, waiting_mark: mark, job } = now.setup;
    const settled = waiting && mark === seen.mark;
    seen.mark = mark;
    if (!settled || mark === seen.read || job.state === "running" || adding || doing) return;
    if (await process()) seen.read = mark;
  }

  async function process() {
    const reply = await postJSON("/api/process");
    if (reply.job && now) {
      now.setup.job = { ...reply.job, stage_label: "Reading files" };
      ctx.job(reply.job);
    }
    return reply.started; // not while something else is at it: then they are read after it
  }

  /* ---------- Doing ---------- */

  /** Press something: its button is busy until it is answered, and what went wrong is said in its step. */
  async function press(step, name, work) {
    if (doing) return;
    finished = false;
    doing = name;
    delete said[step];
    draw();
    try {
      await work();
    } catch (error) {
      said[step] = { text: error.message, tone: "error" };
    }
    doing = "";
    if (live) await look();
  }

  /** ``body`` sent to the set-up's own address, or ``otherwise`` where this CloseDesk doesn't have it. */
  async function send(name, body, otherwise) {
    const address = `/api/setup/${name}`;
    if (!absent.has(address)) {
      try {
        return await postJSON(address, body);
      } catch (error) {
        if (error.status !== 404) throw error;
        absent.add(address);
      }
    }
    return otherwise ? otherwise() : null;
  }

  const connect = () =>
    press("mail", "connect", async () => {
      const reply = await send("outlook", { do: "connect", calendar: false }, () => postJSON("/api/settings/outlook/connect", { agreed: true, calendar: false }));
      if (reply && reply.job) ctx.job(reply.job);
    });

  const outlookAction = (action) =>
    action.id === "connect" ? connect() : press("mail", action.id, () => send("outlook", { do: action.id }, () => postJSON("/api/outlook/sync")));

  const calendarOn = () =>
    press("calendar", "calendar", async () => {
      // Read now, or by itself after the run under way.
      const reply = await send("outlook", { do: "calendar_on" }, () => postJSON("/api/settings/outlook/calendar", { on: true, now: true }));
      if (reply && reply.job) ctx.job(reply.job);
      if (now.setup.answers.calendar !== "yes") await postJSON("/api/setup", { step: "calendar", answer: "yes" });
      again = "";
    });

  const modelAction = (action) =>
    press("model", action.id, async () => {
      // Getting LM Studio itself, or stopping a download, isn't a yes to a model yet.
      if (!["get", "stop_download"].includes(action.id) && now.setup.answers.model !== "yes") await postJSON("/api/setup", { step: "model", answer: "yes" });
      // The yes is to the model that was shown, by its name, and to no other.
      const { suggested } = now.model;
      const stands = await send("model", action.id === "download" && suggested ? { do: "download", name: suggested.name } : { do: action.id });
      modelAsked = null;
      if (stands) modelNow = stands;
      if (stands && ctx.model) ctx.model.told(stands);
      opening = ["start", "again"].includes(action.id);
      again = "";
    });

  const notNow = (step) =>
    press(step, `later-${step}`, async () => {
      again = "";
      await postJSON("/api/setup", { step, answer: "later" });
    });

  function reopen(step) {
    finished = false;
    again = step;
    draw();
    focusStep(step);
  }

  const openFolder = () =>
    press("mail", "folder", async () => {
      const reply = await postJSON("/drop-folder/open");
      said.mail = reply.ok
        ? { text: "The folder is open. Drag your emails into it: they are read by themselves.", tone: "" }
        : { text: reply.message, tone: "error" };
    });

  const processNow = () =>
    press("mail", "process", async () => {
      await process();
      if (!now.setup.waiting) said.mail = { text: "No emails are in the folder yet. Put some in: they are read by themselves.", tone: "" };
    });

  /** Files dropped anywhere on the page (drop_mail.js) or chosen: each goes into the drop folder, then they are read together. */
  async function add(files, folders = 0) {
    finished = false;
    if (adding) {
      lot.push(...files); // dropped while others are on their way: after them
      adding.total = lot.length;
      return draw();
    }
    if (!files.length) {
      said.mail = { text: folders ? A_FOLDER : SAVE_FIRST, tone: "error" };
      return draw();
    }
    const refused = folders ? [A_FOLDER] : [];
    delete said.mail;
    lot = [...files];
    adding = { done: 0, total: lot.length };
    let went = 0;
    for (const file of lot) {
      draw();
      try {
        if (file.size > MAX_BYTES) throw new Error(`${file.name} wasn't added: it is over 200 MB.`);
        if (!(await readable(file))) throw new Error(`${file.name} couldn't be read from where it is. Save it on this computer first, then add it.`);
        await addOne(file);
        went += 1;
      } catch (error) {
        refused.push(error.message);
        if (error.status === 0) break; // CloseDesk isn't answering: nor will it for the rest
      }
      adding.done += 1;
    }
    adding = null;
    if (refused.length) said.mail = { text: refused.slice(0, 2).join(" ") + (refused.length > 2 ? ` And ${refused.length - 2} more weren't added.` : ""), tone: "error" };
    try {
      if (went) late = !(await process());
    } catch (error) {
      said.mail = { text: error.message, tone: "error" };
    }
    await look();
  }

  async function addOne(file) {
    let answer;
    try {
      answer = await fetch(`/api/setup/mail?name=${encodeURIComponent(file.name)}`, { method: "POST", headers: { "X-CloseDesk": "1", "Content-Type": "application/octet-stream" }, body: file, credentials: "same-origin" });
    } catch (error) {
      throw Object.assign(new Error("CloseDesk isn't answering. If it has closed, double-click CloseDesk to start it again."), { status: 0 });
    }
    if (answer.ok) return;
    const why = await answer.json().catch(() => null);
    throw new Error((why && typeof why.detail === "string" && why.detail) || `${file.name} wasn't added (CloseDesk had error ${answer.status}).`);
  }

  /* ---------- Drawing ---------- */

  const button = (name, label, onclick, { main = false, busy = "" } = {}) =>
    h("button", { type: "button", class: `su-btn ${main ? "su-main" : ""}`, dataset: { su: name }, "aria-disabled": doing || adding ? "true" : null, onclick: () => doing || adding || onclick() }, doing === name ? busy || "One moment…" : label);
  const buttons = (...all) => h("div", { class: "su-actions" }, ...all);
  // (Named, as every part the keys can be on is: ``draw`` puts them back on the same one.)
  const link = (name, href, text) => h("a", { href, dataset: { su: name, ...(ctx.home === "/app" ? { nav: "" } : {}) } }, text);
  const words = (step) => (said[step] ? h("p", { class: `su-said ${said[step].tone}`, role: "status" }, said[step].tone === "error" ? icon("alert", 14) : null, h("span", null, said[step].text)) : null);

  /** A bar with what is under way over it. ``percent``: null while it can't be told. */
  const bar = (text, percent, more = "") =>
    h("div", { class: "su-progress" },
      h("p", null, h("b", null, text), more ? ` ${more}` : ""),
      h("div", { class: "su-bar", role: "progressbar", "aria-label": text, "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": percent === null ? null : Math.round(percent) },
        h("span", { class: percent === null ? "moving" : "", style: { width: percent === null ? "30%" : `${Math.max(2, Math.round(percent))}%` } })));

  function reading() {
    const { job } = now.setup;
    if (adding) return bar("Adding your emails", (100 * adding.done) / adding.total, `${adding.done} of ${adding.total}.`);
    const { outlook, setup } = now;
    // Outlook doesn't answer: what is wrong is said in place of a bar that stands still.
    if (outlook.mail.on && outlook.state === "failed" && job.stage === "outlook") return null;
    // How far Outlook's mail is, in the words of Settings and the side bar (outlook_state.py).
    if (outlook.state === "reading" && !(outlook.action && job.state !== "running") && (job.state !== "running" || ["starting", "outlook"].includes(job.stage))) {
      const counted = job.state === "running" && job.total > 1;
      if (!counted || !from || from.stage !== job.stage || job.done < from.done) from = { stage: job.stage, done: job.done, at: Date.now() };
      return bar(outlook.said, outlook.percent, counted ? timeLeft(from, job.done, job.total, Date.now()) : outlook.mail.read ? `${plural(outlook.mail.read, "email")} so far.` : "This can take a few minutes.");
    }
    if (job.state !== "running") {
      from = null;
      if (outlook.mail.on && setup.waiting && !setup.own) return bar("Reading your mail", null);
      return null;
    }
    const counted = job.total > 1;
    if (!counted || !from || from.stage !== job.stage || job.done < from.done) from = { stage: job.stage, done: job.done, at: Date.now() };
    const what = { outlook: "Copying your mail from Outlook", model: "Loading the local AI model", importing: "Reading your mail" }[job.stage] || "Reading your mail";
    return bar(what, counted ? (100 * job.done) / job.total : null, counted ? `${job.done} of ${job.total}. ${timeLeft(from, job.done, job.total, Date.now())}` : "");
  }

  function mailBody(state) {
    const { setup, outlook } = now;
    const progress = reading();
    const none = setup.emails ? "" : "No mail yet. ";
    if (state !== "open") {
      const nothing = outlook.mail.on && !setup.own && !progress && outlook.state === "connected";
      const toRead = outlook.mail.on && !progress && outlook.state === "reading" && outlook.action; // only when it is pressed
      // Connected, and something is in the way (Outlook is closed, say): what, and what to press.
      const stands = outlook.mail.on && !progress && (toRead || !["connected", "reading"].includes(outlook.state)) && outlook.said;
      return [
        stands ? h("p", null, outlook.said) : null,
        stands && outlook.action && outlook.action.id !== "drop" ? buttons(button(outlook.action.id, outlook.action.label, () => outlookAction(outlook.action))) : null,
        stands && !setup.own ? null : progress || h("p", null, nothing ? "Outlook is connected, and no mail was found there yet." : `${plural(setup.own, "email is", "emails are")} in.`),
        outlook.mail.on ? h("p", { class: "su-quiet" }, `CloseDesk copies ${setup.copies}. `, link("folders", `${ctx.settings}#set-outlook`, "Other folders, or further back")) : null,
        words("mail"),
        nothing ? more("ways", "Add emails yourself", ways()) : outlook.mail.on ? null : more("ways", "Add more mail", ways()),
        canConnect(outlook) ? more("connect", "Connect to Outlook as well", h("div", { class: "su-ways" }, ...connecting())) : null,
        nothing ? sample() : null,
      ];
    }
    if (progress) return [progress, words("mail")];
    if (canConnect(outlook)) return [...connecting(none, true), more("ways", "Add emails yourself instead", ways()), sample()];
    // "drop": mail comes in as files here, which is what stands below.
    const press = outlook.action && outlook.action.id !== "drop" ? outlook.action : null;
    const why = outlook.state === "not_windows" ? "On this computer you add the emails yourself. A few are enough to begin with." : outlook.said || "";
    return [
      none || why ? h("p", null, none + why) : null,
      outlook.state === "microsoft_365" ? h("p", null, link("microsoft-365", `${ctx.settings}#set-outlook`, "Microsoft 365 in Settings")) : null,
      press ? buttons(button(press.id, press.label, () => outlookAction(press), { main: true })) : null,
      words("mail"),
      ways(!press),
      sample(),
    ];
  }

  /** Outlook on this computer, not connected yet: what connecting it does, and the button. */
  function connecting(none = "", main = false) {
    const { setup, outlook } = now;
    return [
      h("p", null, `${none}CloseDesk copies your mail and its attachments from Outlook on this computer (${setup.copies}), and keeps them up to date while it is open.`),
      outlook.state === "closed" && outlook.said ? h("p", null, outlook.said) : null,
      h("ul", { class: "su-list" },
        h("li", null, h("b", null, "It only reads."), " Nothing in Outlook is changed, moved, marked read, deleted or sent."),
        h("li", null, "Mail you delete in Outlook is removed from CloseDesk too."),
        h("li", null, "If Outlook asks whether to allow access, choose ", h("b", null, "Allow"), ".")),
      main ? words("mail") : null,
      buttons(button(outlook.action.id, outlook.action.label, () => outlookAction(outlook.action), { main, busy: "Connecting…" })),
    ];
  }

  /** Emails brought in by hand: dropped here, chosen, or put into the drop folder. */
  function ways(main = false) {
    const pick = h("input", { type: "file", multiple: true, hidden: true, onchange: () => add([...pick.files]) });
    return h("div", { class: "su-ways" },
      h("div", { class: "su-drop" },
        h("p", null, h("b", null, "Drop saved emails here"), ", or anywhere on the page. From classic Outlook they can be dragged straight here. Calendar files, zips and documents can be added too."),
        pick,
        buttons(button("choose", "Add mail files", () => pick.click(), { main })),
        h("p", { class: "su-quiet" }, "To save one in the new Outlook, right-click it and choose Save as. In Outlook on the web, right-click it and choose Download.")),
      h("details", { class: "su-folder", open: true },
        h("summary", { dataset: { su: "fold-folder" } }, "Or use the drop folder"),
        h("p", null, "Emails you put in this folder are read by themselves while this page is open: ", h("code", null, now.setup.drop_folder)),
        buttons(button("folder", "Open the drop folder", openFolder), button("process", "Process new mail", processNow))));
  }

  const more = (name, label, body) => h("details", { class: "su-more", dataset: { fold: name } }, h("summary", { dataset: { su: `fold-${name}` } }, label), body);
  // The classic page's button again, where that page was sent without one: Outlook's mail was on its way then.
  const sampleForm = () => h("form", { method: "post", action: "/demo/reload" }, h("button", { class: "su-btn", type: "submit", dataset: { loading: "Loading the sample…" } }, "Load sample mailbox"));
  const sample = () =>
    now.setup.emails
      ? h("p", { class: "su-quiet" }, "What you see now is sample mail. It goes as soon as your own comes in.")
      : h("div", { class: "su-sample" }, h("p", null, h("b", null, "Only looking?"), " Try it with invented mail. It goes as soon as your own comes in."),
          ctx.sampleForm || (ctx.sample ? null : sampleForm()) || buttons(h("button", { type: "button", class: "su-btn", dataset: { su: "sample" }, onclick: (event) => ctx.sample(event.currentTarget) }, "Load sample mailbox")));

  function calendarBody(state) {
    const { outlook } = now;
    if (state === "done" || state === "agreed") return [h("p", null, outlook.calendar.said || "Your meetings show on Today and on the Calendar page."), words("calendar")];
    if (state === "later") return [laterLine("calendar", "Your Outlook calendar isn't read.")];
    return [
      h("p", null, "Your meetings can stand beside your mail. CloseDesk reads when, where and with whom, not the notes in them, and changes nothing."),
      words("calendar"),
      buttons(button("calendar", "Show my meetings", calendarOn, { main: true }), button("later-calendar", "Not now", () => notNow("calendar"))),
    ];
  }

  function modelBody(state) {
    const { model } = now;
    if (state === "done") return [h("p", null, model.said || "It is ready.", model.model && !(model.said || "").includes(model.model) ? h("span", { class: "su-quiet" }, ` ${model.model}`) : null)];
    if (state === "later") return [laterLine("model", "Mail is sorted, searched and checked for fraud without it.")];
    if (state === "busy")
      return [
        bar(model.said || "Getting it ready.", typeof model.percent === "number" ? model.percent : null),
        words("model"),
        model.action ? buttons(button(model.action.id, model.action.label, () => modelAction(model.action))) : null,
      ];
    return [
      h("p", null, "A small AI model that runs on this computer. It writes short summaries, answers questions about your mail and drafts replies. Without it, mail is still sorted, searched and checked for fraud."),
      model.said ? h("p", null, model.said) : null,
      words("model"),
      buttons(model.action ? button(model.action.id, model.action.label, () => modelAction(model.action), { main: true }) : null, button("later-model", "Not now", () => notNow("model"))),
    ];
  }

  const laterLine = (step, text) => h("p", null, `${text} `, h("button", { type: "button", class: "su-link", dataset: { su: `reopen-${step}` }, onclick: () => reopen(step) }, "Set it up"));

  const TITLES = { mail: "Your mail", calendar: "Your calendar", model: "The local AI model (optional)" };
  const BODIES = { mail: mailBody, calendar: calendarBody, model: modelBody };
  const STANDS = { done: "Done", agreed: "Agreed", later: "Not now", busy: "Under way" };

  function draw() {
    if (!now) return;
    node.classList.add("get-started"); // there is something to start with, not the heading alone
    const steps = stepsOf(now, again);
    const next = steps.find((step) => step.state === "open");
    const was = current;
    current = next ? next.id : "";
    const held = document.activeElement && node.contains(document.activeElement) ? document.activeElement : null;
    const key = held && held.dataset ? held.dataset.su || "" : "";
    if (ctx.notRead) keep(before, JSON.stringify(now.setup.not_read), () => ctx.notRead(now.setup.not_read));
    const shown = steps.map((step, index) => {
      const waits = step.state === "open" && step !== next;
      // Drawn again only when something in it changed, so a click isn't lost between press and release.
      const row = parts.querySelector(`[data-step="${step.id}"]`) || h("li", { dataset: { step: step.id } });
      const mark = JSON.stringify([index, step.state, waits, said[step.id], doing, adding, again, step.id === "mail" ? [now.setup, now.outlook, stale()] : step.id === "calendar" ? now.outlook.calendar : now.model]);
      keep(row, mark, () => {
        const unfolded = [...row.querySelectorAll(".su-more[open]")].map((fold) => fold.dataset.fold);
        const built = [
          h("div", { class: "su-head" },
            h("span", { class: "su-no", "aria-hidden": "true" }, step.state === "done" ? icon("check", 14) : String(index + 1)),
            h("h2", { tabindex: "-1" }, TITLES[step.id]),
            STANDS[step.state] ? h("span", { class: "su-stands" }, STANDS[step.state]) : null),
          waits ? null : h("div", { class: "su-body" }, ...BODIES[step.id](step.state)),
        ];
        row.className = `su-step ${waits ? "waits" : step.state}`;
        for (const fold of built[1] ? built[1].querySelectorAll(".su-more") : []) if (unfolded.includes(fold.dataset.fold)) fold.open = true;
        return built;
      });
      return row;
    });
    // The rows stay where they are: moving one would take the keys off it.
    for (const row of [...parts.children]) if (!shown.includes(row)) row.remove();
    shown.forEach((row, index) => parts.children[index] === row || parts.insertBefore(row, parts.children[index] || null));
    drawEnd(steps, next);
    // The keys stay on what they were on, or go on to the step that is next.
    if (held && !node.contains(held)) {
      const same = key && [...node.querySelectorAll("[data-su]")].find((el) => el.dataset.su === key);
      if (same) same.focus({ preventScroll: true });
      else focusStep(current || (steps[steps.length - 1] || {}).id);
    } else if (was && current && was !== current && (!document.activeElement || document.activeElement === document.body)) focusStep(current);
  }

  /** What makes the mail's step worth drawing again beside what CloseDesk said: the time left, every few seconds. */
  const stale = () => (now.setup.job.state === "running" ? Math.floor(Date.now() / 5000) : 0);

  function keep(el, mark, build) {
    if (el.suMark === mark) return;
    el.suMark = mark;
    replace(el, build());
  }

  function focusStep(step) {
    const heading = node.querySelector(`[data-step="${step}"] h2`);
    if (heading) heading.focus();
  }

  function drawEnd(steps, next) {
    const { setup } = now;
    const text = next || opening ? "" : leaving ? `That is all. Opening Today…${steps.some((step) => step.id === "model" && step.state === "busy") ? " The model carries on by itself." : ""}` : setup.own ? "That is all. Everything here can be changed in Settings." : "That is all. Today opens by itself as soon as your first email is in.";
    keep(end, JSON.stringify([text, setup.emails > 0, said.all, Boolean(next)]), () => [
      text ? h("p", { role: "status" }, text) : null,
      words("all"),
      setup.emails ? buttons(h("a", { class: `su-btn ${next ? "" : "su-main"}`, href: ctx.home, dataset: { su: "today", ...(ctx.home === "/app" ? { nav: "" } : {}) } }, "Open Today")) : null,
      setup.emails && next ? h("p", { class: "su-quiet" }, "What is left can be picked up from Today or Settings.") : null,
    ]);
  }

  /* ---------- Coming and going ---------- */

  const shownAgain = () => document.hidden || look();
  function start() {
    if (live) return;
    live = true;
    finished = null;
    letGo = setUpTakes((files, folders) => node.isConnected && (add(files, folders), true));
    document.addEventListener("visibilitychange", shownAgain);
    look();
  }
  function stop() {
    live = false;
    clearTimeout(timer);
    letGo();
    document.removeEventListener("visibilitychange", shownAgain);
  }
  return { node, start, stop };
}

/** Today's quiet line for someone who left the set-up part way: what is left, the way back, and a way to be rid of it. */
export function setupLine(reminder, { href, close }) {
  if (!reminder) return null;
  return h("div", { class: "su-line", id: "setup-line" },
    h("p", null, reminder.said),
    !reminder.left.length ? null : h("div", { class: "su-actions" },
      h("a", { class: "su-btn", href, dataset: { nav: "" } }, "Go on with the set-up"),
      h("button", { type: "button", class: "su-link", onclick: (event) => close(event.currentTarget) }, "Don't remind me")));
}

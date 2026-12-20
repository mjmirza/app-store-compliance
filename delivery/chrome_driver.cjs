// Standalone Playwright adapter for the same draft-only flow used in the in-app browser.
const fs = require("node:fs");
const updateChromeDraft = require("./chrome_draft_browser.js");

function makeBrowser(context, notify) {
    let first = true;
    return { dedicatedProfile: true, tabs: { new: async () => {
        const page = (first && context.pages()[0]) || await context.newPage();
        first = false;
        const snapshot = () => page.locator("body").ariaSnapshot();
        return {
            id: "dedicated",
            url: () => page.url(),
            goto: url => page.goto(url, { waitUntil: "domcontentloaded" }),
            reload: () => page.reload({ waitUntil: "domcontentloaded" }),
            close: () => page.close(),
            markDeliverable: async () => {},
            markHandoff: async () => {},
            requestUserTakeover: async () => notify("owner_action"),
            getAXState: snapshot,
            playwright: {
                domSnapshot: snapshot,
                // The distribution article and its country selector share the same title.
                getByRole: (role, options) => role === "heading" && options?.name === "販売地域"
                    ? page.getByRole(role, { ...options, level: 2 }) : page.getByRole(role, options),
                getByLabel: page.getByLabel.bind(page),
                getByText: page.getByText.bind(page),
                locator: page.locator.bind(page),
                waitForEvent: page.waitForEvent.bind(page),
            },
            awaitAccount: async () => {
                if (!await dashboardReady(page)) {
                    notify("owner_action");
                    throw Error();
                }
            },
        };
    } } };
}

const dashboard = "https://chrome.google.com/webstore/devconsole";
async function dashboardReady(page) {
    const ready = url => url.origin === "https://chrome.google.com"
        && /^\/(?:u\/\d+\/)?webstore\/devconsole\/[a-f0-9-]{36}\/?$/.test(url.pathname);
    await page.waitForURL(url => ready(url) || url.origin === "https://accounts.google.com"
        || (url.origin === "https://chrome.google.com" && url.pathname.endsWith("/register")),
        { timeout: 30000, waitUntil: "domcontentloaded" });
    return ready(new URL(page.url()));
}

function nativeSignIn(profile) {
    // No automation, debugging port, or request for credentials during owner authentication.
    const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
    console.error("本人確認待ち。通常起動の専用 Chrome でログインし、一覧が開いたらその Chrome を ⌘Q で終了してください。");
    const child = require("node:child_process").spawn(chrome, [
        "--user-data-dir=" + profile, "--no-first-run", "--no-default-browser-check", dashboard,
    ], { stdio: "ignore" });
    return new Promise((resolve, reject) => {
        child.once("error", reject);
        child.once("exit", code => code === 0 ? resolve() : reject(Error()));
    });
}

async function authenticatedBrowser(launch, signIn) {
    for (let attempt = 0; attempt < 2; attempt++) {
        const context = await launch();
        try {
            const page = context.pages()[0] || await context.newPage();
            await page.goto(dashboard, { waitUntil: "domcontentloaded" });
            if (await dashboardReady(page)) return context;
        } catch (error) {
            await context.close();
            throw error;
        }
        await context.close();
        if (!attempt) await signIn();
    }
    return null;
}

async function main() {
    const plan = JSON.parse(fs.readFileSync(0, "utf8"));
    if (plan.publisher !== null || plan.item !== null || plan.resumeRevision !== null) throw Error();
    const { chromium } = require(process.argv[2]);
    const profile = process.argv[3];
    const context = await authenticatedBrowser(() => chromium.launchPersistentContext(profile, {
        channel: "chrome", headless: false, locale: "ja-JP", acceptDownloads: true,
        chromiumSandbox: true, viewport: null,
        ignoreDefaultArgs: ["--use-mock-keychain", "--password-store=basic"],
    }), () => nativeSignIn(profile));
    if (!context) {
        process.exitCode = 2;
        return;
    }
    let waiting = false;
    const notify = state => { if (state === "owner_action") waiting = true; };
    process.exitCode = 1;
    try {
        const browser = makeBrowser(context, notify);
        const agent = { documentation: { get: async () => {} } };
        await updateChromeDraft({ getBrowser: async () => browser }, agent, plan, outcome => {
            if (outcome.state === "draft_verified" && outcome.preflight === "passed" && outcome.evidence === "saved")
                process.exitCode = 0;
            if (["draft_discovered", "upload_starting", "package_verified", "draft_verified"].includes(outcome.state))
                console.error(outcome.state);
        });
    } finally {
        if (waiting) process.exitCode = 2;
        await context.close();
    }
}

module.exports = { makeBrowser, authenticatedBrowser };
if (require.main === module) {
    process.exitCode = 3;
    main().catch(() => console.error("Chrome の処理が停止しました。自動再送は行いません。"));
}

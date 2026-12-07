// Use a dedicated verification project. Fixture accounts and audit history stay in its volume.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { randomUUID, randomBytes, X509Certificate, createHash } = require("node:crypto");
const { readFileSync } = require("node:fs");
const { chromium } = require("playwright");

const project = process.env.COMPOSE_PROJECT_NAME || "";
assert.match(project, /^smartstock-ten-check(?:-[a-z0-9-]+)?$/);
const compose = (...args) => execFileSync("docker", ["compose", ...args], { encoding: "utf8" }).trim();
const port = compose("port", "gateway", "443");
assert.match(port, /^127\.0\.0\.1:\d+$/);
const origin = "https://smartstock.localhost:" + port.split(":")[1];
const cert = new X509Certificate(readFileSync(".local/tls/smartstock.localhost.crt"));
const pin = createHash("sha256").update(cert.publicKey.export({ type: "spki", format: "der" })).digest("base64");
const email = randomUUID() + "@example.invalid";
const other = randomUUID() + "@example.invalid";
const password = randomBytes(32).toString("base64url");
function fixture(code) {
  execFileSync("docker", ["compose", "exec", "-T", "backend", "python", "manage.py", "shell", "-c",
    "import json,sys,uuid\nfrom accounts.models import User\nfrom companies.services import bootstrap,mutate\n" +
    "from companies.models import CompanyMembership\ne,p,o=json.load(sys.stdin)\n" + code],
    { input: JSON.stringify([email,password,other]) });
}
async function verify() {
  fixture("User.objects.create_user(e,p)\nUser.objects.create_user(o)");
  const browser = await chromium.launch({args:[`--ignore-certificate-errors-spki-list=${pin}`]});
  try {
    const context = await browser.newContext();
    const a = await context.newPage();
    await a.goto(origin+"/login");
    await a.getByLabel("E-Mail").fill(email);
    await a.getByLabel("Passwort").fill(password);
    await a.getByRole("button",{name:"Anmelden"}).click();
    await a.getByText(/Kein Unternehmen verfügbar/).waitFor();
    fixture("a=bootstrap(uuid.uuid4(),'Firma A',e,'browser check')\nb=bootstrap(uuid.uuid4(),'Company B',o,'browser check')\nmutate(User.objects.get(email=o),b.pk,'add',email=e,role='viewer')");
    await a.reload();
    await a.getByRole("link",{name:"Firma A"}).click();
    await a.getByLabel("Unternehmensname").fill("Firma A GmbH");
    a.on("dialog", d => d.accept());
    await a.getByRole("button",{name:"Speichern"}).click();
    await a.getByRole("heading",{name:"Firma A GmbH"}).waitFor();
    await a.getByLabel("E-Mail",{exact:true}).fill(other);
    await a.getByRole("button",{name:"Mitglied hinzufügen"}).click();
    const member = a.getByRole("article").filter({hasText:other});
    await member.getByLabel("Rolle").selectOption("admin");
    await member.getByRole("button",{name:"Rolle ändern"}).click();
    await member.getByText("Administrator · Aktiv").waitFor();
    await member.getByRole("button",{name:"Deaktivieren",exact:true}).click();
    await member.getByRole("button",{name:"Reaktivieren",exact:true}).click();
    await member.getByText("Administrator · Aktiv").waitFor();
    const b = await context.newPage();
    await b.goto(origin+"/app?lang=en");
    await b.getByRole("link",{name:"Company B"}).click();
    await b.getByText("Role · Viewer").waitFor();
    assert.equal(await b.getByRole("button",{name:"Save"}).count(),0);
    await a.getByRole("heading",{name:"Firma A GmbH"}).waitFor();
    await a.getByRole("link",{name:"Company B"}).click();
    await a.getByText("Rolle · Leseberechtigter").waitFor();
    assert.equal(await a.getByLabel("Unternehmensname").count(),0);
    await a.getByRole("link",{name:"Firma A GmbH"}).click();
    fixture("m=CompanyMembership.objects.get(user__email=e,role='viewer')\nmutate(User.objects.get(email=o),m.company_id,'deactivate',membership_id=m.pk)");
    await b.reload();
    await b.getByRole("alert").filter({hasText:"Access denied."}).waitFor();
    assert.equal(await b.getByRole("link",{name:"Company B"}).count(),0);
    await b.getByRole("link",{name:"Firma A GmbH"}).waitFor();
    await a.getByLabel("Unternehmensname").waitFor();
    console.log("HTTPS company selection, profile and member changes, independent tabs and revocation passed.");
  } finally {
    await browser.close();
  }
}
verify().catch(e => {console.error(e.message); process.exitCode=1;});

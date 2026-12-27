<script setup lang="ts">
import EmailText from "./EmailText.vue";
import { computed, onMounted, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { api, ApiError, type CompanyProfile, type Invitation, type Member } from "./api";
import { dateFormat, displaySiteTime, t } from "./i18n";
import { wholeUnitQuantity } from "./unit-quantity";

import SupplierPriceReviewPanel from "./SupplierPriceReview.vue";

const props = defineProps<{ companyId: string; selfLogin: string; canManageOwners: boolean; canEditProfile: boolean; canReviewSupplierPrices?: boolean }>();
const emit = defineEmits<{ (e: "ownership-changed"): void }>();
const members = ref<Member[]>([]);
const invitations = ref<Invitation[]>([]);
const error = ref<ApiError | null>(null);
const busy = ref(false);
const loaded = ref(false);
const directoryFailed = ref(false);
const directoryBlocked = computed(() => busy.value || directoryFailed.value);
const email = ref("");
const role = ref("Warehouse Employee");
const profile = ref({ legal_name: "", contact_email: "", address: "" });
const notifyDispatch = ref(false);
const orderLimit = ref("0");
const validatedOrderLimit = computed(() => {
  const limit = wholeUnitQuantity(orderLimit.value);
  return limit !== null && limit <= 100000 ? limit : null;
});
const profileSaved = ref(false);
type ProfileWrite = Required<Parameters<typeof api.saveProfile>[0]>;
const profileSaveReadback = shallowRef<ProfileWrite | null>(null);
const profileSaveEvidence = ref<"matched" | "different" | null>(null);
const loadingProfile = ref(false);
const profileReady = ref(false);
const profileVersion = ref("");
const profileConflict = ref(false);
const profileReadIssue = ref<ApiError | null>(null);
const canRetryProfileRead = computed(() => {
  const issue = profileReadIssue.value;
  return issue !== null && (issue.uncertain || issue.status >= 500);
});
let profileReadRevision = 0;
const newOwner = ref("");
const transferred = ref(false);
const reviewingOwner = ref(false);
const shownLink = ref<{ path: string; expires: string } | null>(null);

const ROLES = computed(() =>
  ["Owner", "Administrator", "Branch Manager", "Warehouse Supervisor", "Receiver", "Picker", "Dispatcher", "Purchaser", "Sales", "Cashier", "Technician", "Finance", "Auditor", "Warehouse Employee", "Viewer"].filter((r) => r !== "Owner" || props.canManageOwners),
);
const roleLabel = (r: string) => t("role" + r.replace(/ /g, ""));
const locked = (m: Member) => m.role === "Owner" && !props.canManageOwners;
const input = "field";
const button = "action";

const profileState=()=>JSON.stringify([profile.value,notifyDispatch.value,orderLimit.value]);
watch(profileState, () => {
  profileSaved.value = false;
  profileSaveEvidence.value = null;
}, { flush: "sync" });
let initial="";
function unsaved(){return !!initial && initial!==profileState();}
function warn(e:BeforeUnloadEvent){ if(unsaved()){e.preventDefault();e.returnValue=true;} }
function leave(e:MouseEvent){
  if((e.target as Element)?.closest("a[href],button[data-test=sign-out]") && unsaved() && !window.confirm(t("discardSettings"))){
    e.preventDefault(); e.stopImmediatePropagation();
  }
}
onMounted(()=>{window.addEventListener("beforeunload",warn);document.addEventListener("click",leave,true);});
onBeforeUnmount(()=>{
  ++profileReadRevision;
  window.removeEventListener("beforeunload",warn);
  document.removeEventListener("click",leave,true);
});
function applyProfile(p: CompanyProfile) {
  if (p.company_id !== props.companyId || !/^[0-9a-f]{64}$/.test(p.profile_revision)) {
    throw new ApiError("server", 502, "The profile scope or revision did not match.");
  }
  profileVersion.value = p.profile_revision;
  profileConflict.value = false;
  profile.value = { legal_name: p.legal_name, contact_email: p.contact_email, address: p.address };
  notifyDispatch.value = p.notify_dispatch;
  orderLimit.value = String(p.max_line_quantity);
  initial = profileState();
}
async function loadProfile() {
  if (loadingProfile.value || !props.canEditProfile || profileReady.value) return;
  const revision = ++profileReadRevision;
  loadingProfile.value = true;
  profileReadIssue.value = null;
  try {
    const p = await api.profile(props.companyId);
    if (revision !== profileReadRevision || !props.canEditProfile) return;
    applyProfile(p);
    profileReady.value = true;
  } catch (failure) {
    if (revision === profileReadRevision && props.canEditProfile) {
      profileReadIssue.value = failure instanceof ApiError ? failure : new ApiError("unknown", 0, "Could not read the profile.");
    }
  } finally {
    if (revision === profileReadRevision) loadingProfile.value = false;
  }
}

async function load(includeProfile = false) {
  try {
    const [m, i] = await Promise.all([api.members(props.companyId), api.invitations(props.companyId)]);
    members.value = m.members;
    invitations.value = i.invitations;
    directoryFailed.value = false;
  } catch (e) {
    directoryFailed.value = true;
    error.value = e instanceof ApiError ? e : new ApiError("unknown", 0, "Could not load members and invitations.");
    if ([401, 403].includes(error.value.status) || ["authentication_required", "permission_denied", "company_inactive"].includes(error.value.code)) {
      members.value = [];
      invitations.value = [];
      managing.value = "";
      assignments.value = [];
    }
    return;
  } finally {
    loaded.value = true;
  }
  if (includeProfile && props.canEditProfile) await loadProfile();
}

async function run(action: () => Promise<unknown>, refreshMembers = true) {
  if (busy.value || (refreshMembers && directoryFailed.value)) return;
  busy.value = true;
  error.value = null;
  try {
    await action();
  } catch (e) {
    error.value = e as ApiError;
  } finally {
    if (refreshMembers) await load();
    busy.value = false;
  }
}

const retryDirectory = () => run(() => load(!initial), false);

const change = (m: Member, body: { role?: string; active?: number; can_receive?: number; configure_pc?: number; assemble_pc?: number; pick_orders?: number; dispatch_orders?: number }) =>
  run(() => api.updateMember({ company_id: props.companyId, user: m.user, ...body }));

async function sendInvite() {
  if (directoryBlocked.value) return;
  shownLink.value = null;
  await run(async () => {
    const result = await api.invite({ company_id: props.companyId, email: email.value.trim(), role: role.value, can_receive: role.value === "Warehouse Employee" ? 1 : 0 });
    shownLink.value = { path: location.origin + result.accept_path, expires: result.expires_at };
    email.value = "";
  });
}

async function saveProfile() {
  const maxLineQuantity = validatedOrderLimit.value;
  // Do not start any of the profile writes if the order limit is invalid.
  if (busy.value || profileSaveReadback.value || profileConflict.value || !profileReady.value ||
    !profileVersion.value || !props.canEditProfile || maxLineQuantity === null) return;
  profileSaved.value = false;
  profileSaveEvidence.value = null;
  const body: ProfileWrite = { company_id: props.companyId,
    legal_name: profile.value.legal_name.trim(), contact_email: profile.value.contact_email.trim(),
    address: profile.value.address.trim(), notify_dispatch: notifyDispatch.value, max_line_quantity: maxLineQuantity,
    expected_revision: profileVersion.value };
  const revision = profileReadRevision;
  await run(async () => {
    try {
      const saved = await api.saveProfile(body);
      if (revision !== profileReadRevision || !props.canEditProfile) return;
      applyProfile(saved);
      profileSaved.value = true;
    } catch (failure) {
      if (revision !== profileReadRevision || !props.canEditProfile) return;
      if (failure instanceof ApiError && failure.code === "stale_company_profile") profileConflict.value = true;
      else if (failure instanceof ApiError && (failure.uncertain || failure.status >= 500)) profileSaveReadback.value = body;
      else throw failure;
    }
  }, false);
}

function checkProfileSave() {
  const expected = profileSaveReadback.value;
  if (busy.value || !expected || !props.canEditProfile || expected.company_id !== props.companyId) return;
  return run(async () => {
    const current = await api.profile(expected.company_id);
    if (profileSaveReadback.value !== expected || !props.canEditProfile) return;
    if (current.company_id !== expected.company_id || !/^[0-9a-f]{64}$/.test(current.profile_revision)) {
      throw new ApiError("server", 502, "The profile scope or revision did not match.");
    }
    const matches = current.legal_name === expected.legal_name && current.contact_email === expected.contact_email &&
      current.address === expected.address && current.notify_dispatch === expected.notify_dispatch &&
      current.max_line_quantity === expected.max_line_quantity;
    profileSaveReadback.value = null;
    if (matches) applyProfile(current);
    else if (current.profile_revision !== expected.expected_revision) profileConflict.value = true;
    profileSaveEvidence.value = matches ? "matched" : "different";
  }, false);
}

function loadCurrentProfile() {
  if (busy.value || !profileConflict.value || !props.canEditProfile) return;
  const revision = profileReadRevision;
  return run(async () => {
    const current = await api.profile(props.companyId);
    if (revision !== profileReadRevision || !props.canEditProfile) return;
    applyProfile(current);
    profileSaveEvidence.value = null;
  }, false);
}

async function transfer() {
  if (directoryBlocked.value) return;
  transferred.value = false;
  await run(async () => {
    await api.transferOwnership({ company_id: props.companyId, user: newOwner.value });
    transferred.value = true;
    emit("ownership-changed");
    newOwner.value = "";
  });
}
const candidates = computed(() => members.value.filter((m) => m.active && m.enabled && m.user !== props.selfLogin));

const revoke = (i: Invitation) => run(() => api.revokeInvitation({ company_id: props.companyId, invitation_id: i.invitation_id }));
const day = displaySiteTime;
onMounted(() => load(true));
// The capabilities can arrive after this screen opens (for example after a reload): fetch the profile then.
watch(() => props.canEditProfile, (can) => {
  if (can) { void loadProfile(); return; }
  ++profileReadRevision;
  loadingProfile.value = false;
  profileReady.value = false;
  profileVersion.value = "";
  profileConflict.value = false;
  profileReadIssue.value = null;
  profileSaved.value = false;
  profileSaveReadback.value = null;
  profileSaveEvidence.value = null;
  initial = "";
});
const managing = ref("");
const assignments = ref<Awaited<ReturnType<typeof api.supervisors>>>([]);
async function supervise(user: string, warehouse?: string, enabled?: number) {
  if (directoryBlocked.value) return;
  busy.value = true;
  managing.value = user;
  error.value = null;
  try { assignments.value = await api.supervisors(props.companyId, user, warehouse, enabled); }
  catch (e) { assignments.value = []; error.value = e as ApiError; }
  finally { busy.value = false; }
}
</script>

<template>
  <section class="space-y-6" data-test="members">
    <SupplierPriceReviewPanel v-if="canReviewSupplierPrices" :company-id="companyId" />
    <div v-if="error" role="alert" class="rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="members-error">✕ {{ t("errors." + error.code) }}</div>

    <div v-if="directoryFailed" class="panel" data-test="members-directory-retry">
      <p role="status">{{ t("membersDirectoryRetryHint") }}</p>
      <button type="button" :class="button" :disabled="busy" @click="retryDirectory">{{ t("retry") }}</button>
    </div>

    <p v-if="transferred && !error" role="status" class="rounded border border-green-700 bg-green-50 p-3 text-green-900" data-test="transfer-done">✓ {{ t("transferDone") }}</p>

    <p v-if="error?.code === 'permission_denied' && !members.length" data-test="members-denied">{{ t("noMembersAccess") }}</p>

    <div v-else-if="loaded" class="rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800">
      <h2 class="mb-3 text-xl font-semibold">{{ t("membersTitle") }}</h2>
      <div class="overflow-x-auto">
        <table class="w-full text-sm">
          <thead>
            <tr class="text-start text-slate-700 dark:text-slate-300">
              <th class="text-start">{{ t("memberUser") }}</th><th class="text-start">{{ t("memberRole") }}</th>
              <th class="text-start">{{ t("memberCanReceive") }}</th><th class="text-start">{{ t("ordersTitle") }}</th><th>{{ t("pcTitle") }}</th><th class="text-start">{{ t("memberStatus") }}</th><th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="m in members" :key="m.user" class="border-t border-slate-200 dark:border-slate-700" data-test="member" :data-user="m.user">
              <td class="py-2 pe-2"><EmailText class="code member-login inline-block max-w-full" :address="m.user" /><span v-if="m.user === selfLogin" class="ms-1 text-slate-600 dark:text-slate-300">({{ t("signedInAs", { name: m.name }) }})</span></td>
              <td>
                <select :value="m.role" :disabled="directoryBlocked || locked(m)" :aria-label="t('memberRole') + ' ' + m.user" class="min-h-11 rounded border border-slate-500 bg-white px-2 dark:bg-slate-800" data-test="role" @change="change(m, { role: ($event.target as HTMLSelectElement).value })">
                  <option v-for="r in ROLES.includes(m.role) ? ROLES : [m.role, ...ROLES]" :key="r" :value="r">{{ roleLabel(r) }}</option>
                </select>
              </td>
              <td><label class="inline-flex items-center gap-2"><span class="md:sr-only">{{ t("memberCanReceive") }}</span><input type="checkbox" class="h-5 w-5" :checked="m.can_receive" :disabled="directoryBlocked || locked(m) || m.role === 'Viewer'" :aria-label="t('memberCanReceive') + ' ' + m.user" data-test="can-receive" @change="change(m, { can_receive: ($event.target as HTMLInputElement).checked ? 1 : 0 })" /></label></td>
              <td>
                <label v-for="flag in (['pick_orders','dispatch_orders'] as const)" :key="flag" class="flex min-h-11 items-center gap-2 pe-2">
                  <input type="checkbox" class="h-5 w-5 shrink-0" :data-test="flag"
                    :aria-label="t(flag === 'pick_orders' ? 'orderPick' : 'orderDispatch') + ' ' + m.user"
                    :checked="m.role === 'Administrator' || (!!m[flag] && m.role !== 'Viewer' && m.active)"
                    :disabled="busy || locked(m) || !m.active || !m.enabled || ['Administrator','Viewer'].includes(m.role)"
                    @change="change(m, { [flag]: Number(($event.target as HTMLInputElement).checked) })">
                  {{ t(flag === 'pick_orders' ? 'orderPick' : 'orderDispatch') }}
                </label>
              </td>
              <td><label v-for="flag in (['configure_pc','assemble_pc'] as const)" :key="flag" class="block">
                <input type="checkbox" :checked="m.role === 'Administrator' || (m.role !== 'Viewer' && m[flag])"
                  :disabled="busy || locked(m) || ['Administrator','Viewer'].includes(m.role)"
                  @change="change(m, { [flag]: Number(($event.target as HTMLInputElement).checked) })">
                {{ t(flag === 'configure_pc' ? 'pcConfig' : 'pcBuild') }}
              </label></td>
              <td><span :class="m.active ? 'text-green-800 dark:text-green-300' : 'text-slate-700 dark:text-slate-300'">{{ m.active ? "✓ " + t("memberActive") : "– " + t("memberInactive") }}</span></td>
              <td class="text-end">
                <button v-if="m.active && m.can_receive && !locked(m) && (canManageOwners || m.user !== selfLogin)" class="action" :disabled="directoryBlocked" @click="supervise(m.user)">{{ t("supervisor") }}</button>
                <div v-if="managing === m.user" class="my-2">
                  <p v-if="!busy && !assignments.length">{{ t("noRecords") }}</p>
                  <label v-for="a in assignments" :key="a.warehouse" class="block">
                    <input type="checkbox" :checked="a.enabled" :disabled="directoryBlocked" @change="supervise(m.user,a.warehouse,a.enabled ? 0 : 1)" /> {{ a.label }}
                  </label>
                </div>
                <button type="button" :class="[button, 'border border-slate-500']" :disabled="directoryBlocked || locked(m)" data-test="toggle-active" @click="change(m, { active: m.active ? 0 : 1 })">{{ m.active ? t("deactivate") : t("reactivate") }}</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <form v-if="loaded && members.length" novalidate class="space-y-3 rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800" @submit.prevent="sendInvite">
      <h2 class="text-lg font-semibold">{{ t("inviteTitle") }}</h2>
      <label class="block"><span class="font-medium">{{ t("inviteEmail") }}</span><input v-model="email" type="email" autocomplete="off" :class="input" data-test="invite-email" /></label>
      <label class="block"><span class="font-medium">{{ t("memberRole") }}</span>
        <select v-model="role" :class="input" data-test="invite-role"><option v-for="r in ROLES" :key="r" :value="r">{{ roleLabel(r) }}</option></select>
      </label>
      <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="directoryBlocked" data-test="invite-send">{{ t("inviteSend") }}</button>
      <p v-if="shownLink" role="status" class="rounded border border-green-700 bg-green-50 p-3 text-sm text-green-900" data-test="invite-link">
        ✓ {{ t("inviteLink", { date: day(shownLink.expires) }) }}<br /><span class="code break-all">{{ shownLink.path }}</span>
      </p>
    </form>

    <section v-if="loaded && members.length && canEditProfile && !profileReady" class="panel space-y-2" data-test="profile-read-gate">
      <h2 class="text-lg font-semibold">{{ t("profileTitle") }}</h2>
      <p v-if="profileReadIssue" role="alert">{{ t(canRetryProfileRead ? "profileReadRetryHint" : "errors." + profileReadIssue.code) }}</p>
      <p v-else role="status">{{ t("loading") }}</p>
      <button v-if="canRetryProfileRead" type="button" :class="button" :disabled="busy"
        data-test="profile-read-retry" @click="loadProfile">{{ t("retry") }}</button>
    </section>
    <form v-if="loaded && members.length && canEditProfile && profileReady" novalidate class="space-y-3 rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800" data-test="profile" @submit.prevent="saveProfile">
      <h2 class="text-lg font-semibold">{{ t("profileTitle") }}</h2>
      <fieldset :disabled="busy || loadingProfile || !!profileSaveReadback" class="space-y-3">
        <label class="block"><span class="font-medium">{{ t("profileLegalName") }}</span><input v-model="profile.legal_name" maxlength="140" :class="input" data-test="profile-legal-name" /></label>
        <label class="block"><span class="font-medium">{{ t("profileEmail") }}</span><input v-model="profile.contact_email" type="email" :class="input" data-test="profile-email" /></label>
        <label class="block"><span class="font-medium">{{ t("profileAddress") }}</span><textarea v-model="profile.address" rows="3" :class="input" data-test="profile-address"></textarea></label>
        <label class="flex items-center gap-2"><input v-model="notifyDispatch" type="checkbox" class="h-5 w-5" data-test="profile-notify-dispatch" /><span class="font-medium">{{ t("profileNotifyDispatch") }}</span></label>
        <label class="block"><span class="font-medium">{{ t("profileOrderLimit") }}</span>
          <input v-model="orderLimit" type="text" inputmode="numeric" dir="ltr" :class="input"
            :aria-invalid="validatedOrderLimit === null" data-test="profile-order-limit" />
          <span class="block text-sm text-slate-600 dark:text-slate-300">{{ t("profileOrderLimitHint") }}</span>
          <span v-if="validatedOrderLimit === null" class="block text-sm text-red-800 dark:text-red-300" data-test="profile-order-limit-error">
            {{ t("profileInvalidOrderLimit") }}
          </span>
        </label>
        <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || profileConflict || validatedOrderLimit === null" data-test="profile-save">{{ t("profileSave") }}</button>
      </fieldset>
      <div v-if="profileSaveReadback" class="space-y-2" data-test="profile-save-pending">
        <p role="status">{{ t("profileCheckAfterSave") }}</p>
        <button type="button" :class="button" :disabled="busy" data-test="profile-check-save"
          @click="checkProfileSave">{{ t("profileCheckSaveButton") }}</button>
      </div>
      <div v-else-if="profileConflict" class="space-y-2" data-test="profile-stale">
        <p role="alert">{{ t("profileStaleHint") }}</p>
        <button type="button" :class="button" :disabled="busy" data-test="profile-load-current"
          @click="loadCurrentProfile">{{ t("profileDiscardAndLoad") }}</button>
      </div>
      <p v-else-if="profileSaveEvidence" role="status" data-test="profile-save-readback">
        {{ t(profileSaveEvidence === "matched" ? "profileSaveMatches" : "profileSaveDiffers") }}
      </p>
      <p v-if="profileSaved && !error" role="status" class="text-sm text-green-900 dark:text-green-300" data-test="profile-saved">✓ {{ t("profileSaved") }}</p>
    </form>

    <form v-if="loaded && members.length && canManageOwners" novalidate class="space-y-3 rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800" data-test="transfer" @submit.prevent="!directoryBlocked && (reviewingOwner = true)">
      <h2 class="text-lg font-semibold">{{ t("transferTitle") }}</h2>
      <p class="text-sm">{{ t("transferHelp") }}</p>
      <label class="block"><span class="font-medium">{{ t("transferTarget") }}</span>
        <select v-model="newOwner" @change="reviewingOwner = false" :class="input" data-test="transfer-target"><option value="" disabled></option><option v-for="m in candidates" :key="m.user" :value="m.user">{{ m.user }}</option></select>
      </label>
      <button v-if="!reviewingOwner" type="submit" :class="[button, 'border border-red-700 text-red-900 dark:text-red-200']" :disabled="directoryBlocked || !newOwner" data-test="transfer-submit">{{ t("transferSubmit") }}</button>
      <div v-else class="flex flex-wrap items-center gap-3">
        <strong>{{ t("transferTarget") }} · {{ newOwner }}</strong>
        <button type="button" class="action" @click="reviewingOwner = false">{{ t("cancel") }}</button>
        <button type="button" class="action bg-red-800 text-white" :disabled="directoryBlocked || !newOwner" data-test="transfer-confirm"
          @click="reviewingOwner = false; transfer()">{{ t("transferSubmit") }}</button>
      </div>
    </form>

    <div v-if="loaded && members.length" class="rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800">
      <h2 class="mb-2 text-lg font-semibold">{{ t("invitePending") }}</h2>
      <p v-if="!invitations.length" class="text-sm">{{ t("inviteNone") }}</p>
      <ul v-else class="space-y-2">
        <li v-for="i in invitations" :key="i.invitation_id" class="flex flex-wrap items-center gap-3 text-sm" data-test="invitation">
          <span class="code">{{ i.email }}</span><span>{{ roleLabel(i.role) }}</span><span>{{ t("inviteExpires") }} {{ day(i.expires_at) }}</span>
          <button type="button" :class="[button, 'border border-slate-500']" :disabled="directoryBlocked" data-test="revoke" @click="revoke(i)">{{ t("inviteRevoke") }}</button>
        </li>
      </ul>
    </div>
  </section>
</template>

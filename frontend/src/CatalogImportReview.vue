<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { api, ApiError, type CatalogImportReview } from "./api";
import { CATALOG_CSV_COLUMNS, CATALOG_CSV_TEMPLATE, parseCatalogReviewCsv } from "./catalog-review-csv";
import { numberFormat, t } from "./i18n";

const props = defineProps<{ companyId: string }>();
const emit = defineEmits<{ "session-changed": [error: ApiError] }>();
const picker = ref<HTMLInputElement>();
const fileName = ref("");
const ready = shallowRef<Extract<ReturnType<typeof parseCatalogReviewCsv>, { rows: unknown }>>();
const result = shallowRef<CatalogImportReview>();
const issue = ref<{ key: string; line?: number }>();
const preparing = ref(false), reviewing = ref(false);
let revision = 0, request: AbortController | undefined;
let reviewDeadline: number | undefined;
const REVIEW_DEADLINE_MS = 20_000;

function clearReviewDeadline() {
  window.clearTimeout(reviewDeadline);
  reviewDeadline = undefined;
}


function clear() {
  ++revision;
  const pending = request;
  request = undefined;
  clearReviewDeadline();
  pending?.abort();
  fileName.value = "";
  ready.value = result.value = issue.value = undefined;
  preparing.value = reviewing.value = false;
  if (picker.value) picker.value.value = "";
}
function clearHidden() {
  if (document.visibilityState === "hidden") clear();
}
onMounted(() => {
  document.addEventListener("visibilitychange", clearHidden);
  window.addEventListener("pagehide", clear);
});
onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", clearHidden);
  window.removeEventListener("pagehide", clear);
  clear();
});
watch(() => props.companyId, clear, { flush: "sync" });

async function select(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0];
  clear();
  if (!file) return;
  fileName.value = file.name;
  if (!/\.csv$/i.test(file.name)) { issue.value = { key: "fileType" }; return; }
  if (file.size > 512 * 1024) { issue.value = { key: "fileSize" }; return; }
  const selected = revision;
  preparing.value = true;
  try {
    const bytes = await file.arrayBuffer();
    if (selected !== revision) return;
    const parsed = parseCatalogReviewCsv(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    if ("issue" in parsed) issue.value = { key: parsed.issue, line: parsed.line };
    else ready.value = parsed;
  } catch {
    if (selected === revision) issue.value = { key: "fileRead" };
  } finally {
    if (selected === revision) preparing.value = false;
  }
}

async function review() {
  const draft = ready.value;
  if (!draft || reviewing.value || !props.companyId) return;
  const company = props.companyId;
  const controller = new AbortController();
  request = controller;
  reviewing.value = true;
  result.value = issue.value = undefined;
  reviewDeadline = window.setTimeout(() => {
    if (request !== controller) return;
    reviewDeadline = undefined;
    request = undefined;
    controller.abort();
    reviewing.value = false;
    issue.value = { key: "reviewTimedOut" };
  }, REVIEW_DEADLINE_MS);
  try {
    const checked = await api.validateCatalogImport(company, draft.rows, controller.signal);
    if (request === controller) result.value = checked;
  } catch (error) {
    if (request !== controller) return;
    issue.value = { key: "reviewFailed" };
    if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
      ready.value = undefined;
      emit("session-changed", error);
    }
  } finally {
    if (request === controller) {
      request = undefined;
      clearReviewDeadline();
      reviewing.value = false;
    }
  }
}

const fieldName = (field: string) => (CATALOG_CSV_COLUMNS as readonly string[]).includes(field)
  ? t("catalogImport.fields." + field) : t("catalogImport.field");
const format = (number: number) => numberFormat.value.format(number);
function reviewMessage(entry: CatalogImportReview["errors"][number]) {
  if (!entry.reason) return entry.message;
  if (entry.reason === "invalid_field") {
    const field = (CATALOG_CSV_COLUMNS as readonly string[]).includes(entry.field) ? entry.field : "generic";
    return t("catalogImport.validation." + field);
  }
  if (entry.reason === "repeated_value" && entry.related_row !== undefined && ready.value) {
    return t("catalogImport.reasons.repeated_value", { line: format(ready.value.sourceLines[entry.related_row - 1]) });
  }
  return t("catalogImport.reasons." + entry.reason);
}

const templateHref = "data:text/csv;charset=utf-8," + encodeURIComponent(CATALOG_CSV_TEMPLATE);
</script>

<template>
  <section class="panel space-y-3" data-test="catalog-import-review" aria-labelledby="catalogImportTitle">
    <h2 id="catalogImportTitle" class="text-lg font-semibold">{{ t("catalogImport.title") }}</h2>
    <p class="text-sm">{{ t("catalogImport.scope") }}</p>
    <p class="text-sm"><bdi>{{ t("catalogImport.columnsHint") }}</bdi> <bdi class="code" dir="ltr">sku,name,unit_code</bdi></p>
    <p class="text-sm"><bdi>{{ t("catalogImport.optionalHint") }}</bdi> <bdi class="code" dir="ltr">barcode,approved_rate,sales_rate,tracking</bdi></p>
    <div class="space-y-1">
      <a :href="templateHref" download="smartstock-catalog-template.csv" class="action inline-block border border-slate-500"
        data-test="catalog-review-template">{{ t("catalogImport.template") }}</a>
      <p class="text-sm">{{ t("catalogImport.templateHint") }}</p>
    </div>
    <label class="block">
      <span>{{ t("catalogImport.file") }}</span>
      <input ref="picker" type="file" accept=".csv,text/csv" class="field" data-test="catalog-review-file" @change="select">
    </label>
    <p v-if="fileName" class="break-all text-sm"><bdi>{{ fileName }}</bdi></p>
    <p v-if="preparing || reviewing" role="status">{{ t(preparing ? "catalogImport.reading" : "catalogImport.reviewing") }}</p>
    <p v-if="issue" role="alert" data-test="catalog-review-issue">
      {{ t("catalogImport." + issue.key, { line: issue.line ? format(issue.line) : "" }) }}
    </p>
    <div v-if="ready" class="space-y-2">
      <p class="text-sm">{{ t("catalogImport.ready", { count: format(ready.rows.length) }) }}</p>
      <div class="flex flex-wrap gap-2">
        <button type="button" class="action border border-slate-500" :disabled="reviewing" data-test="catalog-review-submit" @click="review">
          {{ t("catalogImport.validate") }}
        </button>
        <button type="button" class="action border border-slate-500" data-test="catalog-review-clear" @click="clear">{{ t("catalogImport.clear") }}</button>
      </div>
    </div>
    <div v-if="result && ready" class="space-y-2" data-test="catalog-review-result">
      <p role="status">{{ t("catalogImport.result", { valid: format(result.valid), total: format(result.rows) }) }}</p>
      <ul v-if="result.errors.length" class="max-h-64 space-y-1 overflow-auto rounded border border-slate-300 p-2 dark:border-slate-600">
        <li v-for="(entry, index) in result.errors" :key="index" class="text-sm" data-test="catalog-review-row-error">
          <strong>{{ t("catalogImport.line", { line: format(ready.sourceLines[entry.row - 1]) }) }} · {{ fieldName(entry.field) }}</strong>
          <bdi class="ms-1">{{ reviewMessage(entry) }}</bdi>
        </li>
      </ul>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref } from "vue";
import { api, ApiError } from "./api";
import { t } from "./i18n";

const mode = ref<"signin" | "reset">("signin");
const user = ref("");
const password = ref("");
const busy = ref(false);
const error = ref<ApiError | null>(null);
const sent = ref(false);
const logo = import.meta.env.BASE_URL + "logo.svg";
const input = "mt-1 block w-full min-h-11 rounded border border-slate-500 bg-white px-3 text-slate-900 focus:outline-none focus:ring-2 focus:ring-blue-600 dark:bg-slate-800 dark:text-slate-100";
const button = "min-h-11 rounded bg-blue-700 px-4 font-medium text-white focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-600 disabled:opacity-50";

async function submit() {
  error.value = null;
  if (!user.value.trim() || (mode.value === "signin" && !password.value)) {
    error.value = new ApiError("validation_error", 0, "");
    return;
  }
  busy.value = true;
  try {
    if (mode.value === "signin") {
      await api.login(user.value.trim(), password.value);
      location.reload(); // the page needs a fresh CSRF token for the new session
    } else {
      await api.requestReset(user.value.trim());
      sent.value = true;
    }
  } catch (e) {
    error.value = e as ApiError;
  } finally {
    busy.value = false;
  }
}
function switchTo(next: "signin" | "reset") {
  mode.value = next;
  error.value = null;
  sent.value = false;
}
</script>

<template>
  <section class="mx-auto mt-8 max-w-sm rounded border border-slate-300 bg-white p-6 dark:border-slate-700 dark:bg-slate-800" data-test="signin">
    <img :src="logo" alt="" class="mb-3 h-10 w-10" />
    <h2 class="mb-4 text-xl font-semibold">{{ mode === "signin" ? t("signInTitle") : t("resetTitle") }}</h2>
    <form novalidate class="space-y-4" @submit.prevent="submit">
      <div v-if="error" role="alert" class="rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="signin-error">
        ✕ {{ error.code === "validation_error" ? t("fieldErrors.credentials") : t("errors." + error.code) }}
      </div>
      <p v-if="sent" role="status" class="rounded border border-green-700 bg-green-50 p-3 text-green-900" data-test="reset-sent">✓ {{ t("resetSent") }}</p>
      <label class="block">
        <span class="font-medium">{{ t("username") }}</span>
        <input v-model="user" autocomplete="username" :class="input" data-test="usr" />
      </label>
      <label v-if="mode === 'signin'" class="block">
        <span class="font-medium">{{ t("password") }}</span>
        <input v-model="password" type="password" autocomplete="current-password" :class="input" data-test="pwd" />
      </label>
      <button type="submit" :class="button" :disabled="busy" data-test="signin-submit">
        {{ busy ? t("signingIn") : mode === "signin" ? t("signIn") : t("resetSend") }}
      </button>
    </form>
    <p class="mt-4 text-sm">
      <button v-if="mode === 'signin'" type="button" class="min-h-11 underline focus:outline-none focus:ring-2 focus:ring-blue-600" data-test="forgot" @click="switchTo('reset')">{{ t("forgotPassword") }}</button>
      <button v-else type="button" class="min-h-11 underline focus:outline-none focus:ring-2 focus:ring-blue-600" data-test="back" @click="switchTo('signin')">{{ t("backToSignIn") }}</button>
    </p>
  </section>
</template>

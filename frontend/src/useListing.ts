import { ref, onScopeDispose, watch } from "vue";

export function useListing(initial: string, status: string, request: (text: string, status: string, page: number) => Promise<void>) {
  const searchText = ref(initial);
  const stage = ref(status);
  const page = ref(1);
  const total = ref(0);
  const failed = ref(false);
  const fetching = ref(false);
  let timer: ReturnType<typeof setTimeout>;
  let version = 0;
  async function run() {
    const id = ++version;
    fetching.value = true;
    failed.value = false;
    try {
      await request(searchText.value.trim(), stage.value, page.value);
    } catch {
      if (id === version) failed.value = true;
    } finally {
      if (id === version) fetching.value = false;
    }
  }
  watch([searchText, stage], () => {
    page.value = 1;
    clearTimeout(timer);
    timer = setTimeout(run, 200);
  });
  function changePage(next: number) {
    page.value = next;
    clearTimeout(timer);
    run();
  }
  onScopeDispose(() => clearTimeout(timer));
  return { searchText, stage, page, total, failed, fetching, changePage, run };
}

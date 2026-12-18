<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { api, type ApiError, type CurrencyInfo, type QuickCustomer, type QuickProduct } from "./api";
import { formatMoney, t } from "./i18n";
import { salesPriceInput } from "./sales-price-keypad";
import { normalizeDecimalInput } from "./decimal-input";

const props = defineProps<{companyId:string; blocked:boolean}>();
const emit = defineEmits<{saved:[code: string | undefined, message: string]}>();
const source=ref("whatsapp"), name=ref(""), phone=ref(""), notes=ref(""), query=ref("");
const customer=ref<QuickCustomer>(), customers=ref<QuickCustomer[]>([]), products=ref<QuickProduct[]>([]);
const config=ref<CurrencyInfo>(), currency=ref(""), rate=ref(""), sku=ref<HTMLInputElement>();
const lines=ref<{product_id:string;sku:string;unit_price:string;quantity:number;discount_percent:string}[]>([]);
const busy=ref(false), error=ref(""), notice=ref("");
const nameInput=ref<HTMLInputElement>();
const changedRate=ref("");
let previous="", reference="";
// Price and discount are text so a German cashier can type "12,50" and an
// Arabic-speaking cashier can use Arabic digits; both parse to exact cents.
const priceOf=(l:{unit_price:string})=>salesPriceInput(l.unit_price);
const discountOf=(l:{discount_percent:string})=>{
  const value=normalizeDecimalInput(l.discount_percent);
  return value!==null && /^\d{1,2}(?:\.\d{1,2})?$/.test(value) && Number(value)<=99.99 ? value : null;
};
const invalidLines=computed(()=>lines.value.some(l=>priceOf(l)===null || discountOf(l)===null));
const total=computed(()=>lines.value.reduce((sum,l)=>{
  const cents=Math.round(Number(priceOf(l)??0)*100), discount=Math.round(Number(discountOf(l)??0)*100);
  return sum+Math.round(cents*(10000-discount)/10000)*l.quantity;
},0)/100);

function failure(e:unknown){
  const problem=e as ApiError;
  error.value=Object.values(problem.fields??{})[0] || t("errors."+(problem.code||"network"));
}
onMounted(async()=>{
  if(!props.blocked)nameInput.value?.focus({preventScroll:true});
  try{
    config.value=await api.currencies(props.companyId);
    currency.value=config.value.sales_currency;
  }catch(e){failure(e)}
});
watch(name,(value,_,cleanup)=>{
  customers.value=[];
  if(customer.value?.display_name===value)return;
  if(customer.value)phone.value="";
  customer.value=undefined;
  if(!value.trim())return;
  let active=true;
  const timer=setTimeout(async()=>{
    try{
      const found=await api.quickCustomers(props.companyId,value);
      if(active)customers.value=found;
    }catch(e){if(active)failure(e)}
  },150);
  cleanup(()=>{active=false;clearTimeout(timer)});
});
function select(c:QuickCustomer){
  customer.value=c; name.value=c.display_name; phone.value=c.phone||""; customers.value=[]; sku.value?.focus();
}
watch(currency,async value=>{
  rate.value=""; changedRate.value=""; error.value="";
  try{
    const info=await api.currencies(props.companyId,value);
    if(value===currency.value)rate.value=info.rate||"1";
  }catch(e){failure(e)}
});
watch([query,currency],([text,code],_,cleanup)=>{
  products.value=[];
  if(!text.trim()||!code)return;
  let active=true;
  const timer=setTimeout(async()=>{
    try{
      const result=await api.quickProducts(props.companyId,text,code);
      if(active){
        if(lines.value.length && rate.value!==result.rate){
          changedRate.value=result.rate;
          error.value=t("errors.exchange_rate_changed");
          return;
        }
        rate.value=result.rate;
        products.value=result.products;
      }
    }catch(e){if(active)failure(e)}
  },120);
  cleanup(()=>{active=false;clearTimeout(timer)});
});
function add(p?:QuickProduct){
  if(!p)return;
  const row=lines.value.find(l=>l.product_id===p.product_id);
  if(row)row.quantity++;
  else lines.value.push({product_id:p.product_id,sku:p.sku,unit_price:p.unit_price ?? "",quantity:1,discount_percent:"0"});
  query.value="";sku.value?.focus();
}
async function save(){
  if(busy.value||props.blocked||!lines.value.length||invalidLines.value||!rate.value||changedRate.value)return;
  busy.value=true;error.value="";notice.value="";
  const body={company_id:props.companyId,currency:currency.value,expected_rate:rate.value,source:source.value,notes:notes.value,
    ...(customer.value?{customer_id:customer.value.customer_id}:{customer:{display_name:name.value,phone:phone.value}}),
    lines:lines.value.map(l=>({product_id:l.product_id,quantity:l.quantity,unit_price:Number(priceOf(l)),discount_percent:Number(discountOf(l))}))};
  const snapshot=JSON.stringify(body);
  if(snapshot!==previous){reference=crypto.randomUUID();previous=snapshot}
  try{
    const result=await api.directOrder({...body,operation_reference:reference});
    notice.value=t(result.status==="shortage"?"quickShort":"quickDone");
    previous="";lines.value=[];customer.value=undefined;name.value=phone.value=notes.value=query.value="";
    emit("saved", result.display_code, notice.value);
  }catch(e){
    failure(e);
    if((e as ApiError).code==="exchange_rate_changed"){
      try{
        changedRate.value=(await api.currencies(props.companyId,currency.value)).rate||"";
      }catch(problem){failure(problem)}
    }
  }finally{busy.value=false}
  if(notice.value){
    await nextTick();
    nameInput.value?.focus({preventScroll:true});
  }
}
</script>
<template>
  <form class="panel space-y-3" data-test="quick-order" @submit.prevent="save">
    <fieldset class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4" :disabled="blocked||busy">
      <div>
        <label>{{ t("quoteCustomer") }}<input ref="nameInput" v-model="name" class="field" data-test="quick-name" autocomplete="off" :placeholder="t('quickSearch')" maxlength="140" required @keydown.enter.prevent="customers[0] && select(customers[0])"></label>
        <button v-for="c in customers" :key="c.customer_id" type="button" class="action w-full" @click="select(c)">{{ c.display_name }} <bdi>{{ c.phone }}</bdi></button>
      </div>
      <label>{{ t("quickPhone") }}<input v-model="phone" data-test="quick-phone" class="field" type="tel" dir="ltr" :readonly="!!customer" :required="!customer" maxlength="32"></label>
      <label>{{ t("quickSource") }}<select v-model="source" class="field"><option v-for="s in ['whatsapp','store','instagram','website']" :key="s" :value="s">{{ t(s) }}</option></select></label>
      <label>{{ t("quickCurrency") }}<select v-model="currency" class="field" :disabled="!!lines.length" data-test="quick-currency"><option v-for="c in config?.currencies" :key="c">{{ c }}</option></select></label>
      <div class="col-span-full">
        <label>{{ t("quickProduct") }}<input ref="sku" v-model="query" class="field" data-test="quick-sku" autocomplete="off" @keydown.enter.prevent="add(products[0])"></label>
        <button v-for="p in products" :key="p.product_id" type="button" class="action w-full flex flex-wrap gap-x-4 gap-y-1 justify-between text-start" data-test="quick-add" @click="add(p)">
          <bdi>{{ p.sku }} · {{ p.name }}</bdi>
          <span>{{ t("quickAvailable") }} · {{ p.shelves.map(s=>s.warehouse+" / "+s.code+" × "+s.available).join(" · ")||"0" }}</span>
          <bdi>{{ p.unit_price }} {{ currency }}</bdi>
        </button>
      </div>
      <div v-for="(l,i) in lines" :key="l.product_id" class="col-span-full grid grid-cols-2 items-end gap-2 sm:grid-cols-5">
        <strong class="self-center"><bdi>{{ l.sku }}</bdi></strong>
        <label>{{ t("quantity") }}<input v-model.number="l.quantity" type="number" min="1" max="999999" class="field" required></label>
        <label>{{ t("quickPrice") }}<input v-model.trim="l.unit_price" inputmode="decimal" dir="ltr" autocomplete="off" class="field" data-test="quick-price" :aria-invalid="priceOf(l)===null" required></label>
        <label>{{ t("quickDiscount") }}<input v-model.trim="l.discount_percent" inputmode="decimal" dir="ltr" autocomplete="off" class="field" data-test="quick-discount" :aria-invalid="discountOf(l)===null" required></label>
        <button type="button" class="action" @click="lines.splice(i,1)">{{ t("quickDelete") }}</button>
      </div>
      <label class="sm:col-span-2">{{ t("quickNotes") }}<input v-model="notes" class="field" maxlength="2000"></label>
      <div class="self-end">{{ t("quickTotal") }} <strong><bdi>{{ formatMoney(total) }} {{ currency }}</bdi></strong>
        <p v-if="rate && config?.base_currency!==currency"><bdi>{{ formatMoney(total*Number(rate)) }} {{ config?.base_currency }} · × {{ rate }}</bdi></p>
      </div>
      <button v-if="changedRate" type="button" class="action self-end" @click="rate=changedRate;changedRate='';error='';query=''">{{ t("quickCurrency") }} · {{ currency }} × {{ changedRate }} → {{ config?.base_currency }}</button>
      <button v-else class="action primary self-end" data-test="quick-save" :disabled="!lines.length||invalidLines||!rate">{{ t("quickSave") }}</button>
    </fieldset>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="notice" role="status" data-test="quick-result">{{ notice }}</p>
  </form>
</template>
<style scoped>
label,.field {display:block;width:100%;min-width:0}
.field {margin-top:.25rem}
fieldset,fieldset>* {min-width:0}
form fieldset button.action { white-space:normal; overflow-wrap:anywhere; }
</style>

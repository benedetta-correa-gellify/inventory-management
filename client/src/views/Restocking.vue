<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else>
      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.budget') }}</div>
          <div class="stat-value">{{ formatMoney(budget) }}</div>
        </div>
        <div :class="['stat-card', overBudget ? 'danger' : 'success']">
          <div class="stat-label">{{ t('restocking.selectedTotal') }}</div>
          <div class="stat-value">{{ formatMoney(selectedTotal) }}</div>
        </div>
        <div :class="['stat-card', overBudget ? 'danger' : 'warning']">
          <div class="stat-label">{{ t('restocking.remaining') }}</div>
          <div class="stat-value">{{ formatMoney(remaining) }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.longestLeadTime') }}</div>
          <div class="stat-value">{{ t('restocking.days', { count: longestLeadTime }) }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.budgetControl') }}</h3>
        </div>
        <div class="budget-control">
          <input
            type="range"
            class="budget-slider"
            min="0"
            :max="sliderMax"
            :step="step"
            v-model.number="budget"
            :aria-label="t('restocking.budgetControl')"
          />
          <div class="budget-value">{{ formatMoney(budget) }}</div>
        </div>
        <div class="budget-hint">{{ t('restocking.maxBudgetHint', { amount: formatMoney(maxBudget) }) }}</div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendations') }} ({{ rows.length }})</h3>
        </div>

        <div v-if="overBudget" class="alert alert-warning" role="alert">
          {{ t('restocking.overBudget') }}
        </div>
        <div v-if="successMessage" class="alert alert-success" role="status">{{ successMessage }}</div>
        <div v-if="submitError" class="alert alert-danger" role="alert">{{ submitError }}</div>

        <div v-if="rows.length === 0" class="empty-state">{{ t('restocking.noRecommendations') }}</div>
        <div v-else class="table-container">
          <table class="restocking-table">
            <thead>
              <tr>
                <th class="col-check">{{ t('restocking.table.include') }}</th>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.name') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th class="num">{{ t('restocking.table.currentStock') }}</th>
                <th class="num">{{ t('restocking.table.forecastedDemand') }}</th>
                <th class="num">{{ t('restocking.table.shortfall') }}</th>
                <th class="num">{{ t('restocking.table.quantity') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.lineCost') }}</th>
                <th class="num">{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in rows" :key="row.sku" :class="{ excluded: !row.include }">
                <td class="col-check">
                  <input type="checkbox" v-model="row.include" :aria-label="`${t('restocking.table.include')} ${row.sku}`" />
                </td>
                <td><strong>{{ row.sku }}</strong></td>
                <td>{{ translateProductName(row.name) }}</td>
                <td>
                  <span :class="['badge', row.trend]">{{ trendLabel(row.trend) }}</span>
                </td>
                <td class="num">{{ row.current_stock }}</td>
                <td class="num">{{ row.forecasted_demand }}</td>
                <td class="num">{{ row.shortfall }}</td>
                <td class="num">
                  <input
                    type="number"
                    class="qty-input"
                    min="1"
                    :max="row.shortfall"
                    step="1"
                    :value="row.qty"
                    @change="onQtyChange(row, $event)"
                    :aria-label="`${t('restocking.table.quantity')} ${row.sku}`"
                  />
                </td>
                <td class="num">{{ formatMoney(row.unit_cost) }}</td>
                <td class="num"><strong>{{ formatMoney(lineCost(row)) }}</strong></td>
                <td class="num">{{ t('restocking.days', { count: row.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="actions">
          <button
            type="button"
            class="place-order-btn"
            :disabled="!canPlaceOrder"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'

const { t, currentCurrency, currentLocale, translateProductName } = useI18n()

const currencySymbol = computed(() => (currentCurrency.value === 'JPY' ? '¥' : '$'))

const formatMoney = (value) => {
  const n = Number(value)
  if (!isFinite(n)) return `${currencySymbol.value}0`
  return `${currencySymbol.value}${n.toLocaleString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', { maximumFractionDigits: 2 })}`
}

const trendLabel = (trend) => {
  const key = `trends.${trend}`
  const label = t(key)
  return label === key ? trend : label
}

const loading = ref(true)
const error = ref(null)
const budget = ref(0)
const maxBudget = ref(0)
const rows = ref([])
const submitting = ref(false)
// True from a slider move until the matching recommendations arrive: rows on screen belong
// to the old budget in that window, so ordering is blocked.
const refreshing = ref(false)
const successMessage = ref('')
const submitError = ref('')

// Roughly 100 slider positions regardless of max, but never below 1 so the
// slider can still land on whole currency units.
const step = computed(() => Math.max(1, Math.round(maxBudget.value / 100)))

// The browser snaps a range input to min + k*step, so a max that is not a multiple of the
// step (max_budget has cents) would be unreachable. Round the slider max up to a step
// boundary and clamp what we send to the server back to the real maximum.
const sliderMax = computed(() => Math.ceil(maxBudget.value / step.value) * step.value)
const effectiveBudget = () => Math.min(budget.value, maxBudget.value)

// Mirrors the server's per-line rounding to cents so the client total and the server's
// budget check agree (avoids "within budget" in the UI but a 400 on submit).
const lineCost = (r) => Math.round(r.unit_cost * r.qty * 100) / 100

// Per-row edits (include flag, qty) live in `rows`; they are rebuilt from the
// server response each time recommendations are (re)fetched.
const selectedRows = computed(() => rows.value.filter(r => r.include))

const selectedTotal = computed(() =>
  selectedRows.value.reduce((sum, r) => sum + lineCost(r), 0)
)
const remaining = computed(() => effectiveBudget() - selectedTotal.value)
// Small epsilon guards against float noise in unit_cost x qty sums.
const overBudget = computed(() => Math.round(selectedTotal.value * 100) > Math.round(effectiveBudget() * 100))
const longestLeadTime = computed(() =>
  selectedRows.value.reduce((max, r) => Math.max(max, r.lead_time_days), 0)
)
const canPlaceOrder = computed(
  () => !submitting.value && !refreshing.value && selectedRows.value.length > 0 && !overBudget.value
)

const toRows = (items) =>
  items.map(item => ({ ...item, include: true, qty: item.recommended_qty }))

// Clamp typed quantity to 1..shortfall; non-numeric input falls back to 1.
const onQtyChange = (row, event) => {
  let value = Math.floor(Number(event.target.value))
  if (!isFinite(value)) value = 1
  row.qty = Math.min(Math.max(value, 1), Math.max(row.shortfall, 1))
  // Re-sync the DOM since :value won't change if the clamped value equals the old one.
  event.target.value = row.qty
}

// Monotonic request id so a slow, stale response can't overwrite a newer one.
let requestId = 0
const fetchRecommendations = async () => {
  const id = ++requestId
  const data = await api.getRestockingRecommendations(effectiveBudget())
  if (id !== requestId) return
  rows.value = toRows(data.items)
  refreshing.value = false
}

const loadInitial = async () => {
  try {
    loading.value = true
    error.value = null
    // budget=0 is only used to learn max_budget (cost to cover all shortfalls).
    const probe = await api.getRestockingRecommendations(0)
    maxBudget.value = probe.max_budget
    suppressWatch = true
    budget.value = probe.max_budget
    // Watchers run on the next tick; clear the flag afterwards even if the value
    // did not change (e.g. max_budget 0), otherwise it would swallow a real change.
    await nextTick()
    suppressWatch = false
    await fetchRecommendations()
  } catch (err) {
    error.value = t('restocking.loadFailed') + ': ' + err.message
  } finally {
    loading.value = false
  }
}

// Debounced refetch on slider change. `suppressWatch` skips the watcher fire
// caused by our own programmatic budget assignment on load.
let suppressWatch = false
let debounceTimer = null
watch(budget, () => {
  if (suppressWatch) return
  successMessage.value = ''
  submitError.value = ''
  refreshing.value = true
  clearTimeout(debounceTimer)
  debounceTimer = setTimeout(async () => {
    try {
      await fetchRecommendations()
    } catch (err) {
      refreshing.value = false
      submitError.value = t('restocking.loadFailed') + ': ' + err.message
    }
  }, 250)
})

const formatDate = (dateString) => {
  const date = new Date(dateString)
  if (isNaN(date.getTime())) return dateString
  return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric'
  })
}

const placeOrder = async () => {
  if (!canPlaceOrder.value) return
  clearTimeout(debounceTimer)
  submitting.value = true
  successMessage.value = ''
  submitError.value = ''
  try {
    const order = await api.placeRestockingOrder({
      items: selectedRows.value.map(r => ({ sku: r.sku, quantity: r.qty })),
      budget: effectiveBudget()
    })
    successMessage.value = t('restocking.orderSuccess', {
      orderNumber: order.order_number,
      leadTime: order.lead_time_days,
      delivery: formatDate(order.expected_delivery)
    })
    // Refetch so the table reflects the updated state after submission.
    try {
      await fetchRecommendations()
    } catch (err) {
      console.error('Failed to refresh recommendations:', err)
    }
  } catch (err) {
    // Backend returns a detail string on 400 (over budget / unknown sku).
    const detail = err.response?.data?.detail
    submitError.value = typeof detail === 'string'
      ? detail
      : t('restocking.orderFailed') + ': ' + err.message
  } finally {
    submitting.value = false
  }
}

onMounted(loadInitial)
onBeforeUnmount(() => clearTimeout(debounceTimer))
</script>

<style scoped>
.budget-control {
  display: flex;
  align-items: center;
  gap: 1rem;
  padding: 0.5rem 1rem 0;
}

.budget-slider {
  flex: 1;
  accent-color: #0f172a;
}

.budget-value {
  min-width: 110px;
  text-align: right;
  font-weight: 600;
  color: #0f172a;
}

.budget-hint {
  padding: 0.25rem 1rem 1rem;
  font-size: 0.813rem;
  color: #64748b;
}

.restocking-table {
  width: 100%;
}

.col-check {
  width: 70px;
  text-align: center;
}

.num {
  text-align: right;
  white-space: nowrap;
}

.qty-input {
  width: 72px;
  padding: 0.25rem 0.5rem;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  text-align: right;
  color: #0f172a;
}

tr.excluded td {
  color: #64748b;
  opacity: 0.7;
}

.alert {
  margin: 0 1rem 1rem;
  padding: 0.75rem 1rem;
  border-radius: 8px;
  font-size: 0.875rem;
  border: 1px solid;
}

.alert-warning {
  background: #fefce8;
  border-color: #fde68a;
  color: #854d0e;
}

.alert-success {
  background: #f0fdf4;
  border-color: #bbf7d0;
  color: #166534;
}

.alert-danger {
  background: #fef2f2;
  border-color: #fecaca;
  color: #991b1b;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
}

.actions {
  display: flex;
  justify-content: flex-end;
  padding: 1rem;
}

.place-order-btn {
  padding: 0.625rem 1.25rem;
  background: #0f172a;
  color: #fff;
  border: none;
  border-radius: 6px;
  font-weight: 500;
  cursor: pointer;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}
</style>

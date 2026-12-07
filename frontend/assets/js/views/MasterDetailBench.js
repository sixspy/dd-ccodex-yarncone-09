(function () {
  const STATUS_LABEL = {
    queued: "待排缸",
    dyeing: "染色中",
    dyed: "染毕",
    wound: "已络筒",
    finished: "成品",
    shipped: "已出库",
  };

  window.MasterDetailBench = {
    data() {
      return {
        lots: [],
        selectedId: null,
        detail: null,
        timeline: [],
        basket: null,
        cardNo: "",
        stampMsg: "",
        search: "",
        err: "",
        loading: false,
      };
    },
    computed: {
      filteredLots() {
        const q = this.search.trim().toLowerCase();
        if (!q) return this.lots;
        return this.lots.filter(
          (l) =>
            l.lot_code.toLowerCase().includes(q) ||
            (l.color_name && l.color_name.toLowerCase().includes(q))
        );
      },
    },
    methods: {
      statusText(s) {
        return STATUS_LABEL[s] || s;
      },
      async refreshList() {
        this.loading = true;
        this.err = "";
        try {
          const res = await YarnApi.listCones();
          this.lots = res.items || [];
          if (!this.selectedId && this.lots.length) {
            await this.selectLot(this.lots[0].id);
          }
        } catch (e) {
          this.err = e.message;
        } finally {
          this.loading = false;
        }
      },
      async selectLot(id) {
        this.selectedId = id;
        this.stampMsg = "";
        try {
          const [d, t] = await Promise.all([YarnApi.getCone(id), YarnApi.getTimeline(id)]);
          this.detail = d;
          this.timeline = (t.events || []).slice().reverse();
          this.refreshBasket(id);
        } catch (e) {
          this.err = e.message;
        }
      },
      async refreshBasket(id) {
        this.basket = null;
        try {
          this.basket = await YarnApi.getFinishBasket(id);
        } catch (e) {
          // 404 = still no basket yet; not an error for the bench.
          this.basket = null;
        }
      },
      async stamp(kind) {
        this.err = "";
        this.stampMsg = "";
        if (!this.cardNo) {
          this.err = "请先填同一张流程卡号";
          return;
        }
        try {
          const extra = kind === "cone" ? { meters_settled: true } : { color_name: this.detail.lot.color_name };
          const r = await YarnApi.stampFinish(this.selectedId, kind, this.cardNo, this.detail.lot.lot_code, extra);
          this.stampMsg = r.official ? "双戳齐套已升正 " + r.basket_no : "已盖戳 " + kind;
          this.refreshBasket(this.selectedId);
        } catch (e) {
          this.err = e.message;
          this.refreshBasket(this.selectedId);
        }
      },
      async enterBasket() {
        this.err = "";
        this.stampMsg = "";
        try {
          const r = await YarnApi.enterFinishBasket(this.selectedId);
          this.stampMsg = "入成品篮 " + r.basket_no + (r.official ? "（正式）" : "（影子）");
          this.refreshBasket(this.selectedId);
        } catch (e) {
          this.err = e.message;
          this.refreshBasket(this.selectedId);
        }
      },
      basketLabel(b) {
        if (!b) return "尚未入篮";
        if (b.status === "official") return "正式成品篮 " + b.basket_no;
        return "影子成品匣 " + b.basket_no + "（缺戳，不得交接）";
      },
      moistureClass(pct) {
        return pct > 7.5 ? "badge badge-warn" : "badge";
      },
    },
    mounted() {
      this.refreshList();
    },
    template: `
      <div class="master-detail">
        <section class="panel">
          <div class="panel-head">纱批列表</div>
          <div style="padding:10px 12px;border-bottom:1px solid var(--cream-200)">
            <input v-model="search" placeholder="批号 / 色号" style="width:100%;padding:8px;border-radius:8px;border:1px solid var(--cream-200)" />
          </div>
          <ul class="lot-list">
            <li v-for="lot in filteredLots" :key="lot.id"
                :class="{ selected: lot.id === selectedId }"
                @click="selectLot(lot.id)">
              <div class="lot-code">{{ lot.lot_code }}</div>
              <div class="lot-meta">{{ lot.color_name }} · {{ statusText(lot.status) }}</div>
            </li>
          </ul>
        </section>
        <section class="panel" v-if="detail">
          <div class="panel-head">批详情与染程时间线</div>
          <div class="detail-grid">
            <div class="detail-card">
              <h3>{{ detail.lot.lot_code }} — {{ detail.lot.color_name }}</h3>
              <div class="kv">
                <span class="k">混纺</span><span>{{ detail.lot.fiber_blend }}</span>
                <span class="k">状态</span><span>{{ statusText(detail.lot.status) }}</span>
                <span class="k">目标捻度</span><span>{{ detail.lot.target_twist_cpm }} cpm</span>
                <span class="k">含水</span>
                <span><span :class="moistureClass(detail.lot.moisture_pct)">{{ detail.lot.moisture_pct }}%</span></span>
                <span class="k">染缸</span><span>{{ detail.lot.vat_code || '—' }}</span>
                <span class="k">络筒闸门</span>
                <span>{{ detail.winding_gate.allowed ? '可上络筒' : detail.winding_gate.reason }}</span>
                <span class="k">成品篮</span>
                <span>{{ basketLabel(basket) }}</span>
              </div>
              <p class="err" v-if="err">{{ err }}</p>
              <div class="field" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                <input v-model="cardNo" placeholder="流程卡号（两戳须同卡）" style="padding:7px;border-radius:8px;border:1px solid var(--cream-200)" />
                <button class="btn" style="background:var(--cream-200)" :disabled="!!basket" @click="stamp('dye')">盖染色戳</button>
                <button class="btn" style="background:var(--cream-200)" :disabled="!!basket" @click="stamp('cone')">盖络筒戳</button>
                <button class="btn btn-primary" :disabled="!!basket" @click="enterBasket">入成品篮</button>
              </div>
              <p style="color:var(--ok)" v-if="stampMsg">{{ stampMsg }}</p>
            </div>
            <div>
              <div class="panel-head" style="border-radius:8px 8px 0 0">垂直时间线</div>
              <ol class="timeline" style="padding:16px 16px 16px 32px;max-height:420px;overflow:auto">
                <li v-for="ev in timeline" :key="ev.id">
                  <div class="time">{{ ev.occurred_at }}</div>
                  <div class="title">{{ ev.title }}</div>
                  <div>{{ ev.detail }}</div>
                  <div class="lot-meta">{{ ev.event_kind }} · {{ ev.actor }}</div>
                </li>
              </ol>
            </div>
          </div>
        </section>
        <section class="panel" v-else>
          <div class="panel-head">请选择左侧纱批</div>
        </section>
      </div>
    `,
  };
})();
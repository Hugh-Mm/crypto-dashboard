// 五仓策略等“开仓 - 止损 - 2R 平一半 - 分数退出”规则的快速回放，由 lib.py 编译和调用。
// 第 k 天 0 点（UTC）= 第 6k 根 4 小时 K 线的开始；上一根收盘后用当天的分数做决策，按收盘价成交。
// 分数已经除以开仓门槛：|z| >= 1 开仓。同一根 K 线里止损和止盈都碰到按止损算，开盘越过止损按开盘价。
#include <math.h>
#include <stdlib.h>
#include <string.h>
#define MAXP 128

typedef struct { int s, d, be, cut, done[4]; long t; double e, q, q0, r, sl, best, atr, pnl, risk, seen; } Pos;
typedef struct {
  double eq0, risk, maxheat, cap, fee, kstop, ktp, tpfrac, exit_th;  // kstop：止损几倍 ATR；ktp：几 R 止盈（0 为不止盈）
  double trail, trail_from, ddthr, ddmult;                           // 盈利过 trail_from R 后，按最有利价 - trail 倍 ATR 移动止损；回撤超过 ddthr 时风险乘 ddmult
  int slots, side, be, cool_days, nrules;                            // side：1 只做多前一半、只做空后一半，2 相反
  double rn[4]; int rl[4]; double rf[4];                             // 到期规则：满几天、只平亏损的、平多少
} Par;
typedef struct { int s, d, why, pad; double R, pnl, t0, t1; } Tr;    // why：1 止损 2 保本止损 3 止盈 4 分数退出 5 到期 6 大盘反向 7 结束 8 移出名单 9 下架

#define IX(s, t) ((long)(s) * N + (t))
#define ID(s, k) ((long)(s) * ND + (k))

typedef struct { Pos p[MAXP]; int n, nt, maxtr; double eq, fee; double *ct; int *cd, *cw; Tr *tr; } Book;

// 平掉 q0 的 frac；全部平完返回 1（位置 i 由最后一个补上）
static int close_(Book *b, int i, double price, double frac, int why, double t) {
  Pos *P = &b->p[i];
  double q = P->q < P->q0 * frac ? P->q : P->q0 * frac, g = P->d * (price - P->e) * q - price * q * b->fee;
  b->eq += g; P->pnl += g; P->q -= q;
  if (P->q > 1e-12 * P->q0) return 0;
  if (b->nt < b->maxtr) { Tr *z = &b->tr[b->nt]; z->s = P->s; z->d = P->d; z->why = why; z->R = P->pnl / P->risk; z->pnl = P->pnl; z->t0 = P->t; z->t1 = t; }
  b->nt++; b->ct[P->s] = t; b->cd[P->s] = P->d; b->cw[P->s] = why; b->p[i] = b->p[--b->n];
  return 1;
}

static double equity(const Book *b, const double *px) {
  double m = b->eq;
  for (int i = 0; i < b->n; i++) m += b->p[i].d * (px[b->p[i].s] - b->p[i].e) * b->p[i].q;
  return m;
}

// 价格 [S][N]，分数、ATR、先后、单币风险倍数 [S][ND]（缺失为 NaN）；mon：每天属于第几个月；uni[NM][K]：按排名的币，-1 为空；keep[NM][S]：可以继续拿的币
// allow、flip [ND][2]：多 / 空的风险倍数（0 不开）、当天是否全平。curve：每天权益，末尾两格是最终权益和最大回撤。返回成交笔数，爆仓为负
int run(int S, int N, int ND, const double *O, const double *H, const double *L, const double *C, const double *F, const double *score, const double *atr,
        int NM, const int *mon, const int *uni, int K, const unsigned char *keep, const double *prio, const double *allow, const double *rmul,
        const double *flip, const double *minn, const Par *p, int k0, int k1, double *curve, Tr *tr, int maxtr) {
  Book *b = calloc(1, sizeof(Book));
  b->eq = p->eq0; b->fee = p->fee; b->tr = tr; b->maxtr = maxtr;
  b->ct = malloc(S * 8); b->cd = calloc(S, 4); b->cw = calloc(S, 4);
  double *px = calloc(S, 8), peak = p->eq0, ddmax = 0; int *wait = calloc(S, 4), dead = 0;
  for (int i = 0; i < S; i++) b->ct[i] = -1e18;
  for (long t = (long)k0 * 6; t < (long)k1 * 6; t++) {
    for (int i = 0; i < b->n;) {                                      // 1) 止损、止盈、资金费
      Pos *P = &b->p[i]; int s = P->s, d = P->d; double o = O[IX(s, t)];
      if (isnan(o)) { if (!(t - P->seen > 12 && close_(b, i, px[s], 1, 9, t))) i++; continue; }
      P->seen = t;
      double f = F[IX(s, t)];
      if (f != 0) { double c = d * f * P->q * o; b->eq -= c; P->pnl -= c; }
      double adv = d > 0 ? L[IX(s, t)] : H[IX(s, t)], fav = d > 0 ? H[IX(s, t)] : L[IX(s, t)]; px[s] = C[IX(s, t)];
      if (d * (adv - P->sl) <= 0) { close_(b, i, d * (o - P->sl) < 0 ? o : P->sl, 1, P->be ? 2 : 1, t); continue; }
      if (p->ktp > 0 && !P->be && d * (fav - P->e) >= p->ktp * P->r) {
        if ((p->tpfrac > 0 || P->cut) && close_(b, i, P->e + d * p->ktp * P->r, P->cut ? 1 : p->tpfrac, 3, t)) continue;
        P->be = 1;
        double x = P->e * (1 + d * 2 * p->fee);
        if (p->be && d * (x - P->sl) > 0) P->sl = x;
      }
      if (d * (fav - P->best) > 0) P->best = fav;
      if (p->trail > 0 && d * (P->best - P->e) >= p->trail_from * P->r) { double x = P->best - d * p->trail * P->atr; if (d * (x - P->sl) > 0) P->sl = x; }
      i++;
    }
    if (equity(b, px) <= 0) { for (long k = t / 6; k < k1; k++) curve[k - k0] = 1e-9; dead = 1; break; }
    int k = (int)((t + 1) / 6); double T = t + 1;
    if ((t + 1) % 6 == 0 && k < ND) {
      int mo = mon[k];
      for (int i = 0; i < b->n;) {                                    // 2) 分数退出、到期规则
        Pos *P = &b->p[i]; int s = P->s, d = P->d, gone = 0; double z = score[ID(s, k)];
        if (!keep[(long)mo * S + s]) gone = close_(b, i, px[s], 1, 8, T);
        else if (!isnan(z) && d * z <= p->exit_th) gone = close_(b, i, px[s], 1, 4, T);
        else if (flip && flip[k * 2 + (d > 0 ? 0 : 1)] > 0) gone = close_(b, i, px[s], 1, 6, T);
        else for (int j = 0; j < p->nrules && !gone; j++) {
          double cur = (P->pnl + d * (px[s] - P->e) * P->q - px[s] * P->q * p->fee) / P->risk;
          if ((T - P->t) / 6 >= p->rn[j] && !P->be && !P->done[j] && (!p->rl[j] || cur < 0)) {
            P->done[j] = 1; gone = close_(b, i, px[s], p->rf[j], 5, T);
            if (gone) wait[s] = d; else P->cut = 1;
          }
        }
        if (!gone) i++;
      }
      int cs[64], cd[64], nc = 0, n0 = 0; double ck[64]; const int *U = uni + (long)mo * K;   // 3) 可以开的币，按 prio 排队
      while (n0 < K && U[n0] >= 0) n0++;
      for (int i = 0; i < n0; i++) {
        int s = U[i], held = 0;
        for (int j = 0; j < b->n; j++) held |= b->p[j].s == s;
        if (held || isnan(C[IX(s, t)])) continue;
        double z = score[ID(s, k)]; int d = isnan(z) ? 0 : z >= 1 ? 1 : z <= -1 ? -1 : 0;
        if (wait[s] && (isnan(z) || z * wait[s] < 1)) wait[s] = 0;     // 到期平过的，信号消失一次才再开
        if (!d || wait[s] || b->ct[s] == T) continue;
        if (p->cool_days > 0 && (b->cw[s] == 1 || b->cw[s] == 2) && b->cd[s] == d && T - b->ct[s] < 6 * p->cool_days) continue;
        int u = d > 0 ? i : n0 - 1 - i;
        if ((p->side == 1 && u >= n0 / 2) || (p->side == 2 && n0 - 1 - u >= n0 / 2)) continue;
        if (allow[k * 2 + (d > 0 ? 0 : 1)] <= 0 || (rmul && !(rmul[ID(s, k)] > 0))) continue;
        double pr = prio[ID(s, k)]; int j = nc++;
        for (; j > 0 && ck[j - 1] > pr; j--) { cs[j] = cs[j - 1]; cd[j] = cd[j - 1]; ck[j] = ck[j - 1]; }
        cs[j] = s; cd[j] = d; ck[j] = pr;
      }
      for (int i = 0; i < nc && b->n < p->slots; i++) {               // 4) 开仓
        int s = cs[i], d = cd[i]; double pr = C[IX(s, t)], at = atr[ID(s, k)], m = equity(b, px), used = 0, heat = 0;
        if (isnan(at) || at <= 0 || p->kstop * at >= pr) continue;
        for (int j = 0; j < b->n; j++) { Pos *P = &b->p[j]; double h = P->d * (P->e - P->sl) * P->q; used += P->q * px[P->s]; if (h > 0) heat += h; }
        double r = p->kstop * at, rk = p->risk * allow[k * 2 + (d > 0 ? 0 : 1)] * (rmul ? rmul[ID(s, k)] : 1);
        if (p->ddthr > 0 && m < peak * (1 - p->ddthr)) rk *= p->ddmult;
        double a = rk * m, left = p->maxheat * m - heat, lim = p->cap * m - used;
        if (left < a) a = left;
        if (a < .5 * rk * m) continue;                                // 剩余额度不够半笔就不开
        double q = a / r;
        if (q > (lim > 0 ? lim : 0) / pr) q = (lim > 0 ? lim : 0) / pr;
        if (q <= 0 || q * pr < minn[s]) continue;
        b->eq -= q * pr * p->fee; px[s] = pr;
        b->p[b->n++] = (Pos){.s = s, .d = d, .t = t + 1, .e = pr, .q = q, .q0 = q, .r = r, .sl = pr - d * r, .best = pr, .atr = at, .pnl = -q * pr * p->fee, .risk = r * q, .seen = T};
      }
    }
    double m = equity(b, px);
    if (m > peak) peak = m;
    if (1 - m / peak > ddmax) ddmax = 1 - m / peak;
    curve[t / 6 - k0] = m > 1e-9 ? m : 1e-9;
  }
  while (b->n > 0) close_(b, 0, px[b->p[0].s], 1, 7, (double)k1 * 6);
  curve[k1 - k0] = b->eq; curve[k1 - k0 + 1] = ddmax;
  int nt = b->nt;
  free(b->ct); free(b->cd); free(b->cw); free(px); free(wait); free(b);
  return dead ? -nt - 1 : nt;
}

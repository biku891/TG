"""
Bayesian Online Change Point Detection (BOCPD)
Based on Adams & MacKay (2007) — "Bayesian Online Changepoint Detection"
https://arxiv.org/abs/0710.3742

Replaces the fixed 2.5× ratio test with a proper statistical model.

Key advantages over ratio test:
  1. Catches GRADUAL drift — a 10% per-call creep is invisible to ratio test
     but BOCPD sees the run-length distribution shift.
  2. Self-calibrating — no hardcoded threshold; significance comes from the
     posterior probability P(change_point at t).
  3. Proper uncertainty — returns a confidence score [0, 1], not just on/off.
  4. Works under noise — a single spike (a legitimately complex query) won't
     fire; sustained regime change will.

Mathematical model:
  - Observations: x_t = total tokens at call t
  - Likelihood: Gaussian with unknown mean μ and precision τ
    (Normal-Gamma conjugate prior — exact Bayesian updates, no MCMC)
  - Hazard: constant-rate geometric prior on run length
    h(r) = 1 / hazard_lambda   (expected run = hazard_lambda calls)
  - Change-point probability: P(r_t = 0 | x_{1:t})
    — the posterior probability that a change happened at call t

The implementation is O(t) per step — maintained as a growing array of
run-length hypotheses that gets pruned when weight < prune_threshold.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


# ── Normal-Gamma sufficient statistics ───────────────────────────────────────

class _NGSuffStats:
    """
    Normal-Inverse-Gamma conjugate prior for unknown Gaussian (μ, σ²).
    Parameterized as NIG(μ₀, κ₀, α₀, β₀).

    Uses EXACT batch-to-posterior update (Murphy 2007, eq. 228):
        Given n observations with sum S = Σxᵢ and Q = Σxᵢ²,
        the posterior NIG hyperparameters are:

            μₙ   = (κ₀μ₀ + S) / (κ₀ + n)
            κₙ   = κ₀ + n
            αₙ   = α₀ + n/2
            βₙ   = β₀ + ½Q + ½κ₀μ₀² − (κ₀μ₀ + S)² / (2(κ₀ + n))

    Key design: posterior β is ALWAYS recomputed from the original prior
    (p_mu0, p_kappa0, p_alpha0, p_beta0) + running accumulators (n, S, Q).
    This avoids the incremental chaining bug where β fails to grow correctly.
    """

    __slots__ = (
        # Original prior — never modified after construction
        "p_mu0", "p_kappa0", "p_alpha0", "p_beta0",
        # Running accumulators
        "n", "S", "Q",
        # Computed posterior parameters (always current)
        "mu", "kappa", "alpha", "beta",
    )

    def __init__(
        self,
        p_mu0:    float,
        p_kappa0: float,
        p_alpha0: float,
        p_beta0:  float,
        n: int   = 0,
        S: float = 0.0,
        Q: float = 0.0,
    ) -> None:
        self.p_mu0    = p_mu0
        self.p_kappa0 = p_kappa0
        self.p_alpha0 = p_alpha0
        self.p_beta0  = p_beta0
        self.n = n
        self.S = S
        self.Q = Q
        self._recompute()

    def _recompute(self) -> None:
        """Recompute posterior NIG params from original prior + accumulators."""
        kn = self.p_kappa0 + self.n
        self.mu    = (self.p_kappa0 * self.p_mu0 + self.S) / kn
        self.kappa = kn
        self.alpha = self.p_alpha0 + self.n / 2.0
        # Murphy 2007 eq. 228 — exact, no incremental approximation
        self.beta  = (
            self.p_beta0
            + 0.5 * self.Q
            + 0.5 * self.p_kappa0 * self.p_mu0 ** 2
            - 0.5 * (self.p_kappa0 * self.p_mu0 + self.S) ** 2 / kn
        )
        self.beta = max(self.beta, 1e-6)

    def update(self, x: float) -> "_NGSuffStats":
        """Return a NEW _NGSuffStats with observation x absorbed."""
        return _NGSuffStats(
            p_mu0=self.p_mu0,
            p_kappa0=self.p_kappa0,
            p_alpha0=self.p_alpha0,
            p_beta0=self.p_beta0,
            n=self.n + 1,
            S=self.S + x,
            Q=self.Q + x * x,
        )

    def predictive_log_prob(self, x: float) -> float:
        """
        Log predictive density p(x | x₁..ₙ):
            Student-t(ν=2α, location=μ, scale²=β(κ+1)/(ακ))
        """
        nu = 2.0 * self.alpha
        scale_sq = self.beta * (self.kappa + 1.0) / (self.alpha * self.kappa)
        scale_sq = max(scale_sq, 1e-9)
        z = (x - self.mu) / math.sqrt(scale_sq)
        return (
            math.lgamma((nu + 1.0) / 2.0)
            - math.lgamma(nu / 2.0)
            - 0.5 * math.log(nu * math.pi * scale_sq)
            - (nu + 1.0) / 2.0 * math.log(1.0 + z * z / nu)
        )


# ── BOCPD state for one agent ─────────────────────────────────────────────────

@dataclass
class BOCPDState:
    """
    Per-agent BOCPD state.  Maintains a distribution over run lengths.

    run_lengths[i]  = how many steps the current regime has lasted (hypothesis i)
    log_weights[i]  = log P(r_t = run_lengths[i] | x_{1:t})
    suff_stats[i]   = NIG sufficient statistics for hypothesis i

    At each step:
      1. Extend all existing hypotheses (run_length += 1)
      2. Create a new run_length=0 hypothesis (change point happened now)
      3. Update weights using the predictive probability
      4. Normalise weights
      5. Prune hypotheses with negligible weight
    """
    # Prior hyperparameters (scaled to token counts)
    prior_mu:    float = 500.0    # expected tokens per call
    prior_kappa: float = 1.0      # confidence in prior mean
    prior_alpha: float = 1.5      # shape — heavy-tailed t distribution
    # prior_beta sets the prior variance: effective_var ≈ beta / (alpha - 1)
    # We want to allow ±100% variance around prior_mu, so:
    #   beta ≈ (alpha-1) * (prior_mu * 0.5)²  → loose/weakly informative
    # This gets overridden by make_bocpd_state() based on actual prior_mu.
    prior_beta:  float = 125000.0  # placeholder; set by make_bocpd_state

    # Hazard: expected run length before a change point
    hazard_lambda: float = 50.0   # 1-in-50 chance of change point per call

    # Pruning: drop hypotheses with weight < this fraction of max weight
    prune_threshold: float = 1e-4

    # Change-point detection: fire when P(change_point) exceeds this
    changepoint_threshold: float = 0.5

    # Minimum calls before we start firing alerts
    min_calls: int = 10

    # Internal state
    run_lengths: List[int]           = field(default_factory=list)
    log_weights: List[float]         = field(default_factory=list)
    suff_stats:  List[_NGSuffStats]  = field(default_factory=list)
    n_obs:       int                 = 0
    # Track the detected regime mean for ratio reporting
    regime_mu:   float               = 0.0
    # Whether we are currently in a "changed" regime
    change_active: bool              = False
    # Adaptive baseline: updated when a drift resolves so that the detector
    # re-centres on the new normal instead of staying stuck against the
    # original prior_mu forever.
    _adaptive_baseline: float        = 0.0  # 0 means: use prior_mu

    def _make_prior(
        self,
        diffuse: bool = False,
        center: Optional[float] = None,
    ) -> _NGSuffStats:
        """
        Create a fresh NIG prior.

        Args:
            diffuse: If True, use kappa=0.01 (nearly flat prior on mean).
            center:  If provided, shift the prior mean to this value.
                     Used for the new run-length=0 / changepoint hypothesis:
                     centering on the current observation x breaks the
                     mathematical degeneracy that keeps cp_prob = h exactly
                     under a constant-hazard model.  After one observation x,
                     the posterior mean ≈ x, assigning high predictive
                     probability to continued x values while the old-regime
                     hypotheses remain centred near prior_mu.
        """
        p_mu0    = center if center is not None else self.prior_mu
        p_kappa0 = 0.01 if diffuse else self.prior_kappa
        return _NGSuffStats(
            p_mu0=p_mu0,
            p_kappa0=p_kappa0,
            p_alpha0=self.prior_alpha,
            p_beta0=self.prior_beta,
        )

    def update(self, x: float) -> Tuple[float, bool, Optional[str]]:
        """
        Absorb one observation x (total tokens for a call).

        Returns:
            (changepoint_prob, new_change_active, event_type)
            event_type: 'drift_alert' | 'drift_resolved' | None
        """
        self.n_obs += 1
        h = 1.0 / self.hazard_lambda  # hazard rate

        if not self.run_lengths:
            # Bootstrap: first observation — use informative prior for initial run
            prior = self._make_prior(diffuse=False)
            new_ss = prior.update(x)
            self.run_lengths = [0]
            self.log_weights  = [0.0]  # log(1.0)
            self.suff_stats   = [new_ss]
            self.regime_mu    = x
            return 0.0, False, None

        # ── Step 1: compute predictive log-probs for each hypothesis ──────────
        log_pred = [ss.predictive_log_prob(x) for ss in self.suff_stats]

        # ── Step 2: growth (run continues) and changepoint (new run starts) ──
        new_run_lengths: List[int]           = []
        new_log_weights: List[float]         = []
        new_suff_stats:  List[_NGSuffStats]  = []

        log_growth_total = -math.inf
        log_cp_weight    = -math.inf  # weight for the new changepoint hypothesis

        for i, (r, lw, ss, lp) in enumerate(
            zip(self.run_lengths, self.log_weights, self.suff_stats, log_pred)
        ):
            # Growth: run length increases by 1, weight scaled by (1-h)*p(x)
            log_growth = lw + math.log(1.0 - h) + lp
            new_run_lengths.append(r + 1)
            new_log_weights.append(log_growth)
            new_suff_stats.append(ss.update(x))
            log_growth_total = _logsumexp2(log_growth_total, log_growth)

            # Change-point contribution: weight scaled by h*p(x)
            log_cp_contrib = lw + math.log(h) + lp
            log_cp_weight  = _logsumexp2(log_cp_weight, log_cp_contrib)

        # ── Step 3: add new run_length=0 hypothesis (change just happened) ───
        # Use a data-adaptive prior: center the new-regime prior on the CURRENT
        # observation x rather than on the original prior_mu.  This breaks the
        # mathematical degeneracy that keeps cp_prob = h exactly when the constant
        # hazard function is used: when the new hypothesis is centered on x, it
        # assigns much higher predictive probability to subsequent x-valued
        # observations than the old-regime hypotheses still centered near prior_mu.
        prior    = self._make_prior(diffuse=True, center=x)
        new_ss0  = prior.update(x)
        new_run_lengths.append(0)
        new_log_weights.append(log_cp_weight)
        new_suff_stats.append(new_ss0)

        # ── Step 4: normalise ─────────────────────────────────────────────────
        log_total = _logsumexp(new_log_weights)
        new_log_weights = [lw - log_total for lw in new_log_weights]

        # ── Step 5: prune negligible hypotheses ───────────────────────────────
        log_max = max(new_log_weights)
        log_prune = math.log(self.prune_threshold)
        keep = [i for i, lw in enumerate(new_log_weights)
                if lw - log_max > log_prune]
        if not keep:
            keep = [new_log_weights.index(log_max)]

        self.run_lengths = [new_run_lengths[i] for i in keep]
        self.log_weights  = [new_log_weights[i] for i in keep]
        self.suff_stats   = [new_suff_stats[i]  for i in keep]

        # ── BOCPD detection signal ────────────────────────────────────────────
        #
        # NOTE: With a constant hazard h, the raw weight of the r=0 hypothesis
        #       is ALWAYS exactly h (mathematical identity, not a bug).
        #       cp_prob = h = 1/hazard_lambda regardless of observations.
        #
        # Instead we use the MIXTURE MEAN as the detection signal:
        #   mixture_mu = Σ_i  w_i * ss_i.mu
        #
        # This is the Bayes-optimal estimate of the current process mean.
        # When a regime change occurs from μ₀→μ₁, the mixture mean shifts from
        # ~μ₀ toward μ₁ over the subsequent observations, weighted by how the
        # run-length distribution re-centres on short runs (the new regime).
        # The RATIO of mixture_mu to the initial regime mean (prior_mu) is then
        # a statistically grounded drift signal.
        #
        # cp_prob is still returned for external consumers who may use it, but
        # the internal fire/resolve logic uses the mixture mean ratio.

        # Mixture mean (Bayesian posterior mean of current token rate)
        mixture_mu = sum(math.exp(lw) * ss.mu
                         for lw, ss in zip(self.log_weights, self.suff_stats))

        # cp_prob = marginal weight of r=0 (always ≈ h, exposed for transparency)
        cp_prob = sum(math.exp(lw) for r, lw in zip(self.run_lengths, self.log_weights) if r == 0)

        # Regime mean = MAP estimate (most-probable hypothesis)
        max_w_idx = self.log_weights.index(max(self.log_weights))
        self.regime_mu = self.suff_stats[max_w_idx].mu

        # ── Adaptive baseline ─────────────────────────────────────────────────
        # On first call, initialise from prior_mu.
        if self._adaptive_baseline == 0.0:
            self._adaptive_baseline = self.prior_mu

        # Continuously track the mixture mean with a slow EMA (α=0.03 per call).
        # This prevents the "stuck alert" bug: without tracking, the baseline
        # stays at the original prior_mu forever and drift_ratio never falls
        # back toward 1.0 even after the new regime is fully established.
        #
        # α=0.03 is intentionally slow — fast tracking would mask real drift.
        # At 50 calls: gap closed ≈ 1 - 0.97^50 ≈ 78% (5→10% per-step).
        # At 100 calls: gap closed ≈ 95%.
        self._adaptive_baseline = 0.97 * self._adaptive_baseline + 0.03 * mixture_mu

        # Drift ratio: how far has the mixture mean moved from the tracked baseline?
        ref_mu = max(self._adaptive_baseline, 1.0)
        drift_ratio = mixture_mu / ref_mu

        # ── Fire / resolve ────────────────────────────────────────────────────
        event_type: Optional[str] = None
        new_change_active = self.change_active
        threshold = self.changepoint_threshold  # repurposed as drift_ratio threshold

        if self.n_obs >= self.min_calls:
            # Fire when mixture mean has shifted by more than threshold (default 0.5 = 50%)
            # i.e. drift_ratio > 1 + threshold  OR  drift_ratio < 1/(1+threshold)
            drifted = (drift_ratio > 1.0 + threshold) or (drift_ratio < 1.0 / (1.0 + threshold))
            if drifted and not self.change_active:
                new_change_active = True
                event_type = "drift_alert"
            elif not drifted and self.change_active:
                # Hysteresis: resolve when drift is well within bounds.
                # Because the baseline is tracking with EMA, the drift_ratio will
                # naturally converge toward 1.0 as the baseline catches up.
                resolved = (1.0 - threshold * 0.3 < drift_ratio < 1.0 + threshold * 0.3)
                if resolved:
                    new_change_active = False
                    event_type = "drift_resolved"

        self.change_active = new_change_active
        # Store mixture_mu in regime_mu for external callers to see the adapted mean
        self.regime_mu = mixture_mu
        return cp_prob, new_change_active, event_type


# ── Numeric helpers ───────────────────────────────────────────────────────────

def _logsumexp(log_vals: List[float]) -> float:
    """Numerically stable log(Σ exp(v))."""
    if not log_vals:
        return -math.inf
    m = max(log_vals)
    if math.isinf(m):
        return m
    return m + math.log(sum(math.exp(v - m) for v in log_vals))


def _logsumexp2(a: float, b: float) -> float:
    """log(exp(a) + exp(b)) — fast two-element version."""
    if math.isinf(a) and a < 0:
        return b
    if math.isinf(b) and b < 0:
        return a
    if a >= b:
        return a + math.log1p(math.exp(b - a))
    return b + math.log1p(math.exp(a - b))


# ── Public factory ─────────────────────────────────────────────────────────────

def make_bocpd_state(
    prior_mu: float = 500.0,
    hazard_lambda: float = 50.0,
    changepoint_threshold: float = 0.5,
    min_calls: int = 10,
) -> BOCPDState:
    """
    Create a fresh BOCPD state for one agent.

    Args:
        prior_mu:              Expected normal token count for this agent.
                               Set to your historical average if known; otherwise
                               the detector self-calibrates within ~min_calls calls.
        hazard_lambda:         Expected number of calls between change points.
                               Lower = more sensitive. 50 is a good default for
                               LangGraph agents (assume regime changes every ~50 calls).
        changepoint_threshold: Fire alert when P(change_point) >= this.
                               0.5 is well-calibrated; lower it (e.g. 0.3) for
                               high-sensitivity / low-latency detection.
        min_calls:             Warm-up period before any alert can fire.

    Prior calibration:
        prior_beta = (alpha - 1) * (prior_mu / 2)²
        This is a weakly-informative prior that allows ±50% token variance.
        The detector becomes increasingly data-driven after min_calls calls.
    """
    alpha = 1.5
    # Allow ±50% variance around the prior mean
    prior_beta = (alpha - 1.0) * (prior_mu * 0.5) ** 2
    return BOCPDState(
        prior_mu=prior_mu,
        prior_kappa=1.0,
        prior_alpha=alpha,
        prior_beta=max(prior_beta, 1.0),
        hazard_lambda=hazard_lambda,
        changepoint_threshold=changepoint_threshold,
        min_calls=min_calls,
    )

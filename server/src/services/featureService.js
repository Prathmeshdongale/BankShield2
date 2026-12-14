/**
 * featureService.js -- Build the ML feature payload for the new credit-card
 * fraud pipeline (XGBoost trained on credit_card_fraud.parquet).
 *
 * Maps live transaction + account data from the BankShield DB into the
 * 31-feature schema expected by POST /predict on the FastAPI ML service.
 *
 * Feature schema (31 features):
 *   Numeric  (9): transaction_amount, avg_amount_deviation_sigma,
 *                 geo_velocity_kmh, geo_distance_km, session_duration_sec,
 *                 cards_on_device_30d, failed_attempts_before_success,
 *                 account_age_days, chargeback_history_count
 *   Categorical (22): transaction_amount_bin, merchant_category,
 *                     merchant_risk_score, merchant_category_vs_history,
 *                     geo_velocity_bin, geo_distance_bin, merchant_location,
 *                     country_consistency, ip_address_type,
 *                     device_fingerprint_match, session_duration_bin,
 *                     network_carrier_type, cvv_match_status,
 *                     three_ds_auth_result, tokenization_used,
 *                     transaction_velocity_1h, time_of_transaction,
 *                     account_credential_change_recency, card_present_cnp,
 *                     order_shipping_speed, segment, customer_type
 */

import { logger } from '../utils/logger.js';
import {
  countRecentTransactions,
  sumRecentSpend,
  countDistinctMerchants24h,
  getAccountTxnStats,
  getKnownDevices,
  getLastSeenDeviceAndCountry,
  getDegreeOut7d,
  getFanOut1h,
  getRoundTripFlag,
} from '../db/queries/fraudQueries.js';
import { getAccountBalance } from '../db/queries/accountQueries.js';

// ── Helpers ───────────────────────────────────────────────────────────────────

function amountBin(amount) {
  if (amount <  1_000) return 'low';
  if (amount < 10_000) return 'medium';
  if (amount < 50_000) return 'high';
  return 'very_high';
}

function merchantRiskScore(category) {
  const c = (category || '').toLowerCase();
  if (['crypto','gambling','wire_transfer','foreign_exchange','money_transfer'].some(x => c.includes(x)))
    return 'very_high_risk';
  if (['travel','airline','electronics','luxury','jewellery'].some(x => c.includes(x)))
    return 'high_risk';
  if (['retail','clothing','food','restaurant','entertainment'].some(x => c.includes(x)))
    return 'medium_risk';
  return 'low_risk';
}

function merchantCategoryVsHistory(isNewBeneficiary, txnCount) {
  if (txnCount === 0)   return 'no_history';
  if (isNewBeneficiary) return 'never_before_category';
  if (txnCount <= 2)    return 'rare_category';
  if (txnCount <= 10)   return 'occasional_category';
  return 'frequent_category';
}

function geoVelocityBin(kmh) {
  if (kmh > 900) return 'impossible';
  if (kmh > 200) return 'fast';
  return 'normal';
}

function geoDistanceBin(km) {
  if (km < 1)    return 'same_location';
  if (km < 500)  return 'short';
  return 'long';
}

function merchantLocation(txnCountry, homeCountry, lastCountry) {
  if (!txnCountry || txnCountry === homeCountry) return 'home_city';
  if (txnCountry === lastCountry)               return 'same_country';
  return 'foreign_far';
}

function countryConsistency(txnCountry, homeCountry, lastCountry) {
  if (!txnCountry || txnCountry === homeCountry) return 'same_country';
  if (txnCountry === lastCountry)               return 'frequent_travel_country';
  return 'new_country';
}

function ipAddressType(ip) {
  if (!ip) return 'residential';
  if (ip.startsWith('10.') || ip.startsWith('192.168.') || ip.startsWith('172.')) return 'corporate';
  return 'residential';
}

function deviceFingerprintMatch(isNewDevice) {
  return isNewDevice ? 'new_device' : 'known_device';
}

function sessionDurationBin(sec) {
  if (sec < 2)   return 'bot_speed';
  if (sec < 10)  return 'very_fast';
  if (sec < 120) return 'normal';
  return 'slow';
}

function networkCarrierType(channel) {
  const c = (channel || '').toLowerCase();
  if (c === 'atm') return 'mobile_data';
  if (['neft','rtgs','imps'].includes(c)) return 'corporate_vpn';
  return 'wifi';
}

function velocityBin(vel1h) {
  if (vel1h >= 10) return 'burst_pattern';
  if (vel1h >= 5)  return '5x_baseline';
  if (vel1h >= 2)  return '2x_baseline';
  return 'within_normal';
}

function timeOfTransaction(hour) {
  if (hour >= 0  && hour < 6)  return 'late_night_0_5';
  if (hour >= 6  && hour < 12) return 'morning_6_12';
  if (hour >= 12 && hour < 18) return 'afternoon_12_18';
  return 'evening_18_24';
}

function cardPresentCnp(channel) {
  const c = (channel || '').toLowerCase();
  if (c === 'atm')      return 'card_present_swipe';
  if (c === 'pos')      return 'card_present_chip';
  if (c === 'upi')      return 'contactless';
  if (c === 'web')      return 'cnp_online';
  return 'cnp_online';
}

function orderShippingSpeed(channel) {
  const c = (channel || '').toLowerCase();
  if (c === 'atm' || c === 'pos') return 'in_store_pickup';
  return 'standard';
}

/**
 * Build the 31-feature ML payload for the credit-card fraud model.
 *
 * @param {object} txn   - transaction DB row
 * @param {object} ctx   - { account, card, channel, amount, meta }
 * @param {object} client - optional DB client for sub-queries
 */
export const buildFeatureVector = async (txn, ctx = {}, client = null) => {
  const accountId   = txn.source_account_id ?? txn.destination_account_id;
  const amount      = parseFloat(ctx.amount ?? txn.amount);
  const channel     = ctx.channel ?? txn.channel ?? 'api';
  const merchantCat = txn.merchant_category ?? txn.merchant_name ?? '';
  const deviceFp    = ctx.meta?.deviceFp ?? txn.device_fingerprint ?? null;
  const txnCountry  = ctx.meta?.location?.country ?? txn.location_country ?? null;
  const hour        = new Date(txn.created_at ?? Date.now()).getUTCHours();
  const account     = ctx.account ?? null;

  // ── Parallel DB queries ───────────────────────────────────────────────────
  const [
    vel1h,
    vel24h,
    amtSum1h,
    distinctMerch24h,
    stats,
    balanceRow,
    knownDevices,
    lastSeen,
    degreeOut7d,
    fanOut1h,
  ] = await Promise.all([
    countRecentTransactions(accountId, 60),
    countRecentTransactions(accountId, 1440),
    sumRecentSpend(accountId, 60),
    countDistinctMerchants24h(accountId),
    getAccountTxnStats(accountId),
    getAccountBalance(accountId),
    deviceFp ? getKnownDevices(accountId) : Promise.resolve(new Set()),
    getLastSeenDeviceAndCountry(accountId),
    getDegreeOut7d(accountId),
    getFanOut1h(accountId),
  ]).catch((err) => {
    logger.warn(`[featureService] partial failure: ${err.message}`);
    return [1, 3, amount, 1,
            { meanAmount: amount, stdAmount: amount * 0.5, txnCount: 0 },
            null, new Set(), null, 1, 0];
  });

  const accountBalance = parseFloat(balanceRow?.balance ?? account?.balance ?? 0);
  const isNewDevice    = deviceFp ? !knownDevices.has(deviceFp) : false;
  const lastCountry    = lastSeen?.location_country ?? null;
  const homeCountry    = account?.country ?? lastCountry ?? null;

  // Derived sigma: how many std deviations from mean
  const meanAmt  = stats.meanAmount || amount;
  const stdAmt   = stats.stdAmount  || (amount * 0.5) || 1;
  const sigma    = Math.min(Math.max((amount - meanAmt) / (stdAmt + 1), -5), 10);

  // Account age in days
  const createdAt    = account?.created_at ?? account?.opened_at ?? null;
  const accountAgeDays = createdAt
    ? Math.floor((Date.now() - new Date(createdAt).getTime()) / 86_400_000)
    : 365;

  // Chargeback count from stats
  const chargebackCount = stats.chargebackCount ?? 0;

  // Cards on device: use degreeOut7d as proxy
  const cardsOnDevice = Math.min(degreeOut7d, 10);

  // Session duration: use a rough estimate from channel
  const sessionSec = channel === 'web' ? 45 : channel === 'mobile' ? 30 : 5;

  // ── Build the 31-feature payload ──────────────────────────────────────────
  const payload = {
    // ── Numeric (9) ──────────────────────────────────────────────────────────
    transaction_amount             : amount,
    avg_amount_deviation_sigma     : parseFloat(sigma.toFixed(3)),
    geo_velocity_kmh               : 0.0,          // not available in real-time
    geo_distance_km                : 0.0,          // not available in real-time
    session_duration_sec           : sessionSec,
    cards_on_device_30d            : cardsOnDevice,
    failed_attempts_before_success : 0,            // from auth logs (not available)
    account_age_days               : accountAgeDays,
    chargeback_history_count       : chargebackCount,

    // ── Categorical (22) ─────────────────────────────────────────────────────
    transaction_amount_bin           : amountBin(amount),
    merchant_category                : merchantCat || 'retail',
    merchant_risk_score              : merchantRiskScore(merchantCat),
    merchant_category_vs_history     : merchantCategoryVsHistory(false, stats.txnCount ?? 0),
    geo_velocity_bin                 : 'normal',
    geo_distance_bin                 : 'same_location',
    merchant_location                : merchantLocation(txnCountry, homeCountry, lastCountry),
    country_consistency              : countryConsistency(txnCountry, homeCountry, lastCountry),
    ip_address_type                  : ipAddressType(txn.ip_address),
    device_fingerprint_match         : deviceFingerprintMatch(isNewDevice),
    session_duration_bin             : sessionDurationBin(sessionSec),
    network_carrier_type             : networkCarrierType(channel),
    cvv_match_status                 : 'cvv2_match',
    three_ds_auth_result             : 'frictionless_pass',
    tokenization_used                : 'emv_chip_token',
    transaction_velocity_1h          : velocityBin(vel1h),
    time_of_transaction              : timeOfTransaction(hour),
    account_credential_change_recency: 'no_recent_change',
    card_present_cnp                 : cardPresentCnp(channel),
    order_shipping_speed             : orderShippingSpeed(channel),
    segment                          : 'B_regular',
    customer_type                    : 'customer_based',

    // ── Pass-through for logging ──────────────────────────────────────────────
    source_account_id      : txn.source_account_id ?? null,
    destination_account_id : txn.destination_account_id ?? null,
    ip_address             : txn.ip_address ?? null,
    channel,
    amount,                // legacy alias
  };

  logger.debug(
    `[featureService] txn=${txn.id} amt=${amount} ` +
    `vel1h=${vel1h} deviceNew=${isNewDevice} ` +
    `amtBin=${payload.transaction_amount_bin} ` +
    `mRisk=${payload.merchant_risk_score} vel1hBin=${payload.transaction_velocity_1h}`
  );

  return payload;
};

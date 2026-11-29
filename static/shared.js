export const $ = (id) => document.getElementById(id);
export const cases = {
  "LAB-001": [
    "教学机房分期改造",
    "按两间机房的主机接口、调拨库存与安装班次，编制分批采购方案。",
  ],
  "LAB-002": [
    "供应延迟复核",
    "复核乙方报价推迟到货后，首批教学工位仍可保障的数量。",
  ],
  "LAB-003": [
    "预算压缩复核",
    "在预算收紧的情况下，核对完整交付的资金缺口与可执行的备选分单。",
  ],
  "LAB-004": [
    "制度换版复核",
    "申请单采用新版制度，核查各项结论是否有对应版本的条款支持。",
  ],
  "LAB-005": [
    "跨楼联考机房保障",
    "统筹三间机房的联考改造，在分批施工、供应配额和预算约束下完成采购核验。",
  ],
};
export const kinds = {
  request: "采购申请",
  room: "机房需求",
  crew: "施工班次",
  stock: "库存",
  transit: "在途调拨",
  offer: "供应商报价",
  quota: "配送配额",
  freight: "整单运费",
};
export const money = (c) =>
  new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: Number(c) % 100 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  }).format(Number(c) / 100);
export const roomName = (s) => (/^[A-Z]$/.test(s) ? s + " 机房" : s);
export const day = (d) => "D+" + d;
export const node = (tag, className, text) => {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined && text !== null) el.textContent = text;
  return el;
};
export const option = (value, text) => {
  const el = node("option", "", text);
  el.value = value;
  return el;
};
export async function api(path, options) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const detail =
      typeof body?.detail === "string"
        ? body.detail
        : "请检查输入或重新加载台账。";
    const err = Error(detail + "（" + res.status + "）");
    err.status = res.status;
    throw err;
  }
  return body;
}
export function readStore(key, fallback) {
  try {
    return JSON.parse(sessionStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}

const COPY = Object.freeze({
  advancedHint: [
    "匹配模式 · 评论区 · 日期/体积/时长 · 排序",
    "Match mode · Comments · Date/size/duration · Sort",
    "一致方法 · コメント · 日付/容量/再生時間 · 並び順",
  ],
  durationLabel: [
    "视频时长区间 (秒，可只填一个)",
    "Video duration range (seconds, one end optional)",
    "動画の再生時間範囲（秒、片方のみ可）",
  ],
  durationEmpty: [
    "没有符合时长条件的视频",
    "No videos match the duration range",
    "再生時間の条件に一致する動画はありません",
  ],
  durationEmptyHint: [
    "返回上一步调整视频时长区间后重新搜索。",
    "Return to the previous step, adjust the duration range, then search again.",
    "前の手順に戻り、再生時間の範囲を変更して再検索してください。",
  ],
  backToConditions: [
    "返回修改条件",
    "Change conditions",
    "条件を変更",
  ],
});

export function newViewText(key, language = "zh-CN") {
  const row = COPY[key];
  if (!row) throw new Error("Unknown new-view locale key: " + key);
  if (language === "en") return row[1];
  if (language === "ja") return row[2];
  return row[0];
}

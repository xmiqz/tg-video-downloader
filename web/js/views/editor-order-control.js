import { activeGroupOrder } from "./active-group-order.js";
import { activeLanguage } from "../i18n.js";

const words = {
  "zh-CN": ["条目排序","原顺序","文件名升序","文件名降序","日期从早到晚","日期从晚到早","大小从小到大","大小从大到小"],
  en: ["Item order","Original order","Name ascending","Name descending","Oldest first","Newest first","Smallest first","Largest first"],
  ja: ["項目の並び順","元の順序","ファイル名昇順","ファイル名降順","日付が古い順","日付が新しい順","サイズが小さい順","サイズが大きい順"],
};
const modes = ["original","name-asc","name-desc","date-asc","date-desc","size-asc","size-desc"];
export function editorOrder(rows, mode, language = activeLanguage()) {
  return activeGroupOrder(rows, mode, language);
}
export function labelEditorOrder(select, language = activeLanguage()) {
  const [label, ...titles] = words[language] || words["zh-CN"];
  const value = modes.includes(select.value) ? select.value : "original";
  select.setAttribute("aria-label", label);
  select.textContent = "";
  modes.forEach((mode, i) => {
    const option = (select.ownerDocument || document).createElement("option");
    option.value = mode;
    option.textContent = titles[i];
    select.appendChild(option);
  });
  select.value = value;
}

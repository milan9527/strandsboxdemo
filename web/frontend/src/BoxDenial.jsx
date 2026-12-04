import React from "react";
import { ShieldX } from "lucide-react";

export const isBoxDenial = (result) =>
  result?.outcome === "blocked" &&
  ["box_policy", "box_network", "os_sandbox"].includes(result.enforcer);

export default function BoxDenialNotice({ count }) {
  if (!count) return null;
  return <div className="box-denial-notice" role="status" aria-live="polite" aria-atomic="true">
    <ShieldX size={22} aria-hidden="true" />
    <div><strong>Box 已拦截 {count} 次越界请求</strong><span>安全边界已生效。查看高亮步骤中的拒绝原因和实际返回。</span></div>
  </div>;
}

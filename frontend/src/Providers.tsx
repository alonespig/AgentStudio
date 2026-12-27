import { useState } from "react";
import { Badge, Button, TextField } from "@radix-ui/themes";
import { Cable, KeyRound, Unplug } from "lucide-react";
import { toast } from "sonner";
import { api, type Provider } from "./api";
import { Modal, useRows } from "./shared";

const vendors = { openai: "OpenAI", deepseek: "DeepSeek" };
export function Providers() {
  const { items, setItems, state } = useRows<Provider>("/providers");
  const [action, dialog] = useState<{
    vendor: keyof typeof vendors;
    remove: boolean;
  }>();
  const [testing, setTesting] = useState("");
  function put(record: Provider) {
    setItems((previous) => [
      ...previous.filter((row) => row.vendor !== record.vendor),
      record,
    ]);
  }
  async function test(vendor: string) {
    setTesting(vendor);
    try {
      put(await api<Provider>("/providers/" + vendor + "/test", {}));
      toast.success("连接成功，模型列表已更新");
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setTesting("");
    }
  }
  async function submit(data: FormData) {
    if (!action) return;
    const path = "/providers/" + action.vendor;
    if (action.remove) {
      await api(path, {}, "DELETE");
      setItems(items.filter((p) => p.vendor !== action.vendor));
    } else put(await api<Provider>(path, { key: data.get("key") }, "PUT"));
    toast.success(action.remove ? "已断开连接" : "已加密保存，请测试连接");
    dialog(undefined);
  }
  return (
    <>
      <h1>模型连接</h1>
      <p>管理个人 API 密钥。测试连接只读取供应商的模型列表，不发送项目代码。</p>
      {state || (
        <div className="sheet">
          {(Object.keys(vendors) as (keyof typeof vendors)[]).map((vendor) => {
            const p = items.find((r) => r.vendor === vendor);
            return (
              <section key={vendor}>
                <div className="line">
                  <div className="tile">
                    <Cable size={21} />
                  </div>
                  <div className="grow">
                    <strong>{vendors[vendor]}</strong>{" "}
                    <Badge color={p?.checked_at ? "teal" : "gray"}>
                      {p?.checked_at ? "已验证" : p ? "待验证" : "未连接"}
                    </Badge>
                    <p>
                      {p
                        ? "API Key ····" + p.suffix
                        : vendor === "openai"
                          ? "api.openai.com"
                          : "api.deepseek.com"}
                    </p>
                  </div>
                  <div className="actions">
                    {p && (
                      <Button
                        variant="soft"
                        disabled={!!testing}
                        loading={testing === vendor}
                        onClick={() => test(vendor)}
                      >
                        测试连接
                      </Button>
                    )}
                    <Button
                      disabled={!!testing}
                      variant={p ? "outline" : "solid"}
                      onClick={() => dialog({ vendor, remove: false })}
                    >
                      <KeyRound size={16} />
                      {p ? "更新密钥" : "添加密钥"}
                    </Button>
                    {p && (
                      <Button
                        disabled={!!testing}
                        variant="ghost"
                        color="red"
                        aria-label="断开连接"
                        onClick={() => dialog({ vendor, remove: true })}
                      >
                        <Unplug size={17} />
                      </Button>
                    )}
                  </div>
                </div>
                {p?.checked_at && (
                  <details>
                    <summary>
                      上次验证获取 {p.models.length} 个模型 ·{" "}
                      {new Date(p.checked_at).toLocaleString()}
                    </summary>
                    {p.models.map((m) => (
                      <Badge color="gray" key={m}>
                        {m}
                      </Badge>
                    ))}
                  </details>
                )}
              </section>
            );
          })}
        </div>
      )}
      {action && (
        <Modal
          title={
            vendors[action.vendor] +
            (action.remove ? " · 断开连接" : " · API Key")
          }
          action={action.remove ? "断开连接" : "加密保存"}
          submit={submit}
          close={() => dialog(undefined)}
        >
          {action.remove ? (
            <p>仅删除本平台保存的连接。如需吊销密钥，请前往供应商控制台。</p>
          ) : (
            <label>
              API Key
              <TextField.Root
                required
                name="key"
                type="password"
                autoComplete="new-password"
                minLength={12}
                maxLength={512}
                size="3"
                placeholder="粘贴供应商密钥"
              />
            </label>
          )}
        </Modal>
      )}
    </>
  );
}

import { useState } from "react";
import {
  Avatar,
  Badge,
  Button,
  Dialog,
  IconButton,
  Table,
  TextField,
} from "@radix-ui/themes";
import { Copy, KeyRound, Search, UserPlus } from "lucide-react";
import { toast } from "sonner";
import { Email } from "./Credentials";
import { api, type Issued, type User } from "./api";
import { Modal, useRows } from "./shared";

export function Accounts() {
  const { items, setItems, state } = useRows<User>("/admin/users");
  const [query, search] = useState("");
  const [issued, setIssued] = useState<Issued>();
  const [dialog, setDialog] = useState<
    { mode: "add" } | { mode: "reset" | "status"; target: User }
  >();
  const matched = items.filter((p) =>
    p.email.includes(query.toLowerCase().trim()),
  );
  const target = dialog && "target" in dialog ? dialog.target : undefined;
  async function submit(data: FormData) {
    if (dialog?.mode === "status") {
      const { target } = dialog;
      const changed = await api<User>(
        "/admin/users/" + target.id,
        { active: !target.active },
        "PATCH",
      );
      setItems(items.map((p) => (p.id === changed.id ? changed : p)));
      toast.success(changed.active ? "账号已启用" : "账号已停用");
    } else {
      const response = target
        ? await api<Issued>("/admin/users/" + target.id + "/reset-password", {})
        : await api<Issued>("/admin/users", { email: data.get("email") });
      setIssued(response);
      setItems([
        response.account,
        ...items.filter((p) => p.id !== response.account.id),
      ]);
      search("");
    }
    setDialog(undefined);
  }
  const title =
    dialog?.mode === "add"
      ? "添加账号"
      : dialog?.mode === "reset"
        ? "重置密码"
        : target?.active
          ? "停用账号"
          : "启用账号";
  return (
    <>
      <header>
        <h1>账号管理</h1>
        <Button onClick={() => setDialog({ mode: "add" })}>
          <UserPlus size={17} />
          添加账号
        </Button>
      </header>
      <p>使用邮箱分配平台账号。停用或重置密码会注销该成员的所有会话。</p>
      <div className="toolbar">
        <TextField.Root
          aria-label="搜索邮箱"
          placeholder="搜索邮箱"
          value={query}
          onChange={(e) => search(e.target.value)}
        >
          <TextField.Slot>
            <Search size={16} />
          </TextField.Slot>
        </TextField.Root>
        <span>共 {matched.length} 人</span>
      </div>
      {state || (
        <Table.Root variant="surface" className="users">
          <Table.Header>
            <Table.Row>
              {["邮箱", "角色", "登录状态", "操作"].map((t) => (
                <Table.ColumnHeaderCell key={t}>{t}</Table.ColumnHeaderCell>
              ))}
            </Table.Row>
          </Table.Header>
          <Table.Body>
            {matched.map((p) => (
              <Table.Row key={p.id} align="center">
                <Table.RowHeaderCell>
                  <div className="identity">
                    <Avatar size="2" fallback={p.email[0].toUpperCase()} />
                    <span>{p.email}</span>
                  </div>
                </Table.RowHeaderCell>
                <Table.Cell>{p.is_admin ? "超级管理员" : "成员"}</Table.Cell>
                <Table.Cell>
                  <Badge
                    color={
                      !p.active
                        ? "gray"
                        : p.must_change_password
                          ? "amber"
                          : "teal"
                    }
                  >
                    {!p.active
                      ? "已停用"
                      : p.must_change_password
                        ? "待改密"
                        : "已启用"}
                  </Badge>
                </Table.Cell>
                <Table.Cell>
                  {p.is_admin ? (
                    <span className="muted">当前账号</span>
                  ) : (
                    <div className="ops">
                      <Button
                        variant="ghost"
                        onClick={() => setDialog({ mode: "reset", target: p })}
                      >
                        重置密码
                      </Button>
                      <Button
                        variant="ghost"
                        color={p.active ? "red" : "indigo"}
                        onClick={() => setDialog({ mode: "status", target: p })}
                      >
                        {p.active ? "停用" : "启用"}
                      </Button>
                    </div>
                  )}
                </Table.Cell>
              </Table.Row>
            ))}
          </Table.Body>
        </Table.Root>
      )}
      {!state && !matched.length && <p>没有匹配的账号</p>}
      {dialog && (
        <Modal
          title={title}
          action={dialog.mode === "add" ? "生成临时密码" : title}
          submit={submit}
          close={() => setDialog(undefined)}
        >
          {target ? (
            <p>
              {target.email} ·{" "}
              {dialog.mode === "reset"
                ? "旧密码将立即失效，并生成一次性显示的临时密码。"
                : target.active
                  ? "该用户将无法继续访问工作台。"
                  : "该用户将恢复登录权限。"}
            </p>
          ) : (
            <>
              <Email />
              <p>创建后将显示临时密码，请私下交给成员。系统不会发送邮件。</p>
            </>
          )}
        </Modal>
      )}
      {issued && (
        <Dialog.Root open>
          <Dialog.Content
            maxWidth="440px"
            onEscapeKeyDown={(e) => e.preventDefault()}
            onPointerDownOutside={(e) => e.preventDefault()}
          >
            <Dialog.Title>
              <KeyRound size={20} /> 临时密码已生成
            </Dialog.Title>
            <Dialog.Description className="muted">
              {issued.account.email}{" "}
              首次登录时需更改密码。关闭后无法再次查看此密码。
            </Dialog.Description>
            <div className="secret">
              <code>{issued.temporary_password}</code>
              <IconButton
                variant="soft"
                aria-label="复制密码"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(
                      issued.temporary_password,
                    );
                    toast.success("已复制临时密码");
                  } catch {
                    toast.error("复制失败，请手动选中密码复制");
                  }
                }}
              >
                <Copy size={17} />
              </IconButton>
            </div>
            <div className="actions">
              <Button onClick={() => setIssued(undefined)}>已保存，关闭</Button>
            </div>
          </Dialog.Content>
        </Dialog.Root>
      )}
    </>
  );
}

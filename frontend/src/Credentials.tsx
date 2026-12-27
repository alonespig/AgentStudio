import { useState } from "react";
import { TextField, IconButton } from "@radix-ui/themes";
import { Eye, EyeOff, LockKeyhole, Mail } from "lucide-react";

export function Email({ login = false }: { login?: boolean }) {
  return (
    <label>
      邮箱
      <TextField.Root
        size="3"
        type="email"
        name="email"
        maxLength={254}
        required
        autoComplete={login ? "username" : "off"}
        placeholder="name@example.com"
      >
        <TextField.Slot>
          <Mail size={18} />
        </TextField.Slot>
      </TextField.Root>
    </label>
  );
}

export function Password({
  name,
  title,
  create = false,
}: {
  name: string;
  title: string;
  create?: boolean;
}) {
  const [show, visible] = useState(false);
  return (
    <label>
      {title}
      <TextField.Root
        size="3"
        name={name}
        type={show ? "text" : "password"}
        maxLength={128}
        minLength={create ? 12 : 1}
        placeholder={create ? "至少 12 个字符" : "输入" + title}
        autoComplete={create ? "new-password" : "current-password"}
        required
      >
        <TextField.Slot>
          <LockKeyhole size={18} />
        </TextField.Slot>
        <TextField.Slot>
          <IconButton
            type="button"
            variant="ghost"
            color="gray"
            aria-label={(show ? "隐藏" : "显示") + title}
            onClick={() => visible(!show)}
          >
            {show ? <EyeOff size={18} /> : <Eye size={18} />}
          </IconButton>
        </TextField.Slot>
      </TextField.Root>
    </label>
  );
}

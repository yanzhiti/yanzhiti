import { useCallback, useState } from "react";
import { Dropdown, Input, Modal, message } from "@/components/ui";
import type { MenuProps } from "@/components/ui";
import { FilePlus, FolderPlus, Pencil, Trash2, Copy } from "lucide-react";
import { workspaceApi } from "../../api/modules/workspace";

interface FileTreeContextMenuProps {
  children: React.ReactNode;
  path: string;
  isFolder: boolean;
  onRefresh: () => void;
}

export default function FileTreeContextMenu({
  children,
  path,
  isFolder,
  onRefresh,
}: FileTreeContextMenuProps) {
  const [renaming, setRenaming] = useState(false);
  const [renameValue, setRenameValue] = useState("");
  const [creatingFile, setCreatingFile] = useState(false);
  const [creatingFolder, setCreatingFolder] = useState(false);
  const [newName, setNewName] = useState("");

  const basePath = isFolder ? path : path.split("/").slice(0, -1).join("/");

  const handleCopyPath = useCallback(() => {
    navigator.clipboard.writeText(path).then(
      () => message.success("Path copied"),
      () => message.error("Failed to copy path"),
    );
  }, [path]);

  const handleDelete = useCallback(() => {
    Modal.confirm({
      title: "Delete",
      content: `Are you sure you want to delete "${path}"?`,
      okText: "Delete",
      okType: "danger",
      cancelText: "Cancel",
      onOk: async () => {
        try {
          await workspaceApi.deleteCodeFile(path);
          message.success("Deleted");
          onRefresh();
        } catch (err) {
          message.error(
            err instanceof Error ? err.message : "Delete failed",
          );
        }
      },
    });
  }, [path, onRefresh]);

  const handleRenameSubmit = useCallback(async () => {
    const trimmed = renameValue.trim();
    if (!trimmed) {
      setRenaming(false);
      return;
    }
    const parts = path.split("/");
    const newPath =
      parts.length > 1
        ? parts.slice(0, -1).concat(trimmed).join("/")
        : trimmed;
    try {
      await workspaceApi.renameCodeFile(path, newPath);
      message.success("Renamed");
      setRenaming(false);
      onRefresh();
    } catch (err) {
      message.error(err instanceof Error ? err.message : "Rename failed");
    }
  }, [path, renameValue, onRefresh]);

  const handleCreateSubmit = useCallback(
    async (type: "file" | "folder") => {
      const trimmed = newName.trim();
      if (!trimmed) {
        if (type === "file") setCreatingFile(false);
        else setCreatingFolder(false);
        return;
      }
      const fullPath = basePath ? `${basePath}/${trimmed}` : trimmed;
      try {
        await workspaceApi.createCodeFile(fullPath, type);
        message.success(type === "file" ? "File created" : "Folder created");
        setCreatingFile(false);
        setCreatingFolder(false);
        setNewName("");
        onRefresh();
      } catch (err) {
        message.error(
          err instanceof Error ? err.message : "Create failed",
        );
      }
    },
    [basePath, newName, onRefresh],
  );

  const menuItems: MenuProps["items"] = [];

  // New File / New Folder — shown for folders and root area
  if (isFolder || !path) {
    menuItems.push(
      {
        key: "new-file",
        icon: <FilePlus size={13} />,
        label: "New File",
        onClick: () => {
          setNewName("");
          setCreatingFile(true);
        },
      },
      {
        key: "new-folder",
        icon: <FolderPlus size={13} />,
        label: "New Folder",
        onClick: () => {
          setNewName("");
          setCreatingFolder(true);
        },
      },
      { type: "divider", key: "divider" },
    );
  }

  // Rename / Delete / Copy Path — shown for actual items (not empty area)
  if (path) {
    menuItems.push(
      {
        key: "rename",
        icon: <Pencil size={13} />,
        label: "Rename",
        onClick: () => {
          const name = path.split("/").pop() ?? "";
          setRenameValue(name);
          setRenaming(true);
        },
      },
      {
        key: "delete",
        icon: <Trash2 size={13} />,
        label: "Delete",
        danger: true,
        onClick: handleDelete,
      },
      { type: "divider", key: "divider" },
      {
        key: "copy-path",
        icon: <Copy size={13} />,
        label: "Copy Path",
        onClick: handleCopyPath,
      },
    );
  }

  return (
    <>
      <Dropdown
        menu={{ items: menuItems }}
        trigger={["contextMenu"]}
      >
        {children}
      </Dropdown>

      {/* Inline rename input */}
      {renaming && (
        <Modal
          title="Rename"
          open={renaming}
          onOk={handleRenameSubmit}
          onCancel={() => setRenaming(false)}
          okText="Rename"
          cancelText="Cancel"
          destroyOnHidden
        >
          <Input
            autoFocus
            value={renameValue}
            onChange={(e: any) => setRenameValue(e.target.value)}
            onPressEnter={handleRenameSubmit}
          />
        </Modal>
      )}

      {/* Inline create file input */}
      {creatingFile && (
        <Modal
          title="New File"
          open={creatingFile}
          onOk={() => handleCreateSubmit("file")}
          onCancel={() => setCreatingFile(false)}
          okText="Create"
          cancelText="Cancel"
          destroyOnHidden
        >
          <Input
            autoFocus
            placeholder="filename"
            value={newName}
            onChange={(e: any) => setNewName(e.target.value)}
            onPressEnter={() => handleCreateSubmit("file")}
          />
        </Modal>
      )}

      {/* Inline create folder input */}
      {creatingFolder && (
        <Modal
          title="New Folder"
          open={creatingFolder}
          onOk={() => handleCreateSubmit("folder")}
          onCancel={() => setCreatingFolder(false)}
          okText="Create"
          cancelText="Cancel"
          destroyOnHidden
        >
          <Input
            autoFocus
            placeholder="folder name"
            value={newName}
            onChange={(e: any) => setNewName(e.target.value)}
            onPressEnter={() => handleCreateSubmit("folder")}
          />
        </Modal>
      )}
    </>
  );
}

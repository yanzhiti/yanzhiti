import React from 'react';
import styles from './ui.module.less';

export interface TreeNodeData {
  title?: React.ReactNode;
  key: string | number;
  children?: TreeNodeData[];
  selectable?: boolean;
  disabled?: boolean;
}

export interface TreeProps {
  treeData?: TreeNodeData[];
  defaultExpandAll?: boolean;
  defaultExpandedKeys?: (string | number)[];
  onSelect?: (selectedKeys: (string | number)[]) => void;
  className?: string;
  style?: React.CSSProperties;
}

const TreeNode: React.FC<{ node: TreeNodeData; expandAll: boolean; depth: number }> = ({ node, expandAll, depth }) => {
  const [expanded, setExpanded] = React.useState(expandAll);
  const hasChildren = node.children && node.children.length > 0;

  const toggle = () => {
    if (hasChildren) setExpanded(!expanded);
  };

  return (
    <li className={styles.treeNode}>
      <div className={styles.treeNodeContent} style={{ paddingLeft: depth * 18 }}>
        {hasChildren && (
          <span className={styles.treeSwitcher} onClick={toggle}>
            {expanded ? '▾' : '▸'}
          </span>
        )}
        {!hasChildren && <span className={styles.treeSwitcherLeaf}>•</span>}
        <span className={styles.treeNodeTitle}>{node.title}</span>
      </div>
      {hasChildren && expanded && (
        <ul className={styles.treeChildList}>
          {node.children!.map(child => (
            <TreeNode key={child.key} node={child} expandAll={expandAll} depth={depth + 1} />
          ))}
        </ul>
      )}
    </li>
  );
};

export const Tree: React.FC<TreeProps> = ({ treeData = [], defaultExpandAll = false, className, style }) => {
  if (!treeData || treeData.length === 0) return null;
  return (
    <ul className={[styles.tree, className ?? ''].join(' ')} style={style}>
      {treeData.map(node => (
        <TreeNode key={node.key} node={node} expandAll={defaultExpandAll} depth={0} />
      ))}
    </ul>
  );
};
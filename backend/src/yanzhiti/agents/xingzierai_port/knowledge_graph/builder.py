# -*- coding: utf-8 -*-
"""GraphBuilder - Build knowledge graphs from code and documents.

From Graphify:
- Local AST parsing for code structure
- Parallel LLM sub-agents for graph construction
- Incremental building support
"""

import asyncio
import ast
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .graph import EdgeType, GraphEdge, GraphNode, KnowledgeGraph, NodeType

logger = logging.getLogger(__name__)


@dataclass
class BuildConfig:
    """Configuration for graph building."""
    max_file_size: int = 100000
    supported_extensions: List[str] = field(default_factory=lambda: [
        ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs",
        ".md", ".txt", ".json", ".yaml", ".yml", ".toml",
    ])
    enable_ast_parsing: bool = True
    enable_llm_enrichment: bool = False
    max_concurrent_builders: int = 4
    chunk_size: int = 2000


class GraphBuilder:
    """Build knowledge graphs from code and documents.

    Uses AST parsing for code and parallel LLM sub-agents
    for document understanding.

    Usage:
        builder = GraphBuilder()
        graph = await builder.build_from_directory("/path/to/project")
    """

    def __init__(
        self,
        llm_fn: Optional[Callable] = None,
        config: Optional[BuildConfig] = None,
    ):
        """Initialize graph builder.

        Args:
            llm_fn: Optional LLM function for enrichment
            config: Build configuration
        """
        self.llm_fn = llm_fn
        self.config = config or BuildConfig()

    async def build_from_directory(
        self,
        directory: str,
        graph: Optional[KnowledgeGraph] = None,
    ) -> KnowledgeGraph:
        """Build knowledge graph from a directory.

        Args:
            directory: Path to directory
            graph: Optional existing graph to extend

        Returns:
            KnowledgeGraph with extracted nodes and edges
        """
        graph = graph or KnowledgeGraph()
        dir_path = Path(directory)

        if not dir_path.exists():
            logger.error(f"Directory not found: {directory}")
            return graph

        files = self._collect_files(dir_path)

        # Create module nodes for directories
        self._build_directory_structure(dir_path, graph)

        # Parse files in parallel
        semaphore = asyncio.Semaphore(self.config.max_concurrent_builders)

        async def parse_file(filepath: Path):
            async with semaphore:
                return await self._parse_file(filepath, graph)

        await asyncio.gather(*[parse_file(f) for f in files])

        # Build cross-file relationships
        self._build_cross_file_edges(graph)

        logger.info(
            f"Built graph: {graph.node_count} nodes, {graph.edge_count} edges "
            f"from {len(files)} files"
        )

        return graph

    async def build_from_file(
        self,
        filepath: str,
        graph: Optional[KnowledgeGraph] = None,
    ) -> KnowledgeGraph:
        """Build knowledge graph from a single file.

        Args:
            filepath: Path to file
            graph: Optional existing graph

        Returns:
            KnowledgeGraph
        """
        graph = graph or KnowledgeGraph()
        await self._parse_file(Path(filepath), graph)
        return graph

    async def build_from_text(
        self,
        text: str,
        source_name: str = "input",
        graph: Optional[KnowledgeGraph] = None,
    ) -> KnowledgeGraph:
        """Build knowledge graph from text content.

        Args:
            text: Text content
            source_name: Name for the source
            graph: Optional existing graph

        Returns:
            KnowledgeGraph
        """
        graph = graph or KnowledgeGraph()

        doc_node = graph.add_node(GraphNode(
            type=NodeType.DOCUMENT,
            name=source_name,
            description=text[:200],
        ))

        sections = self._split_into_sections(text)
        for i, section in enumerate(sections):
            section_node = graph.add_node(GraphNode(
                type=NodeType.SECTION,
                name=f"{source_name}#section_{i}",
                description=section[:200],
                metadata={"content": section},
            ))
            graph.add_edge(GraphEdge(
                source_id=doc_node.id,
                target_id=section_node.id,
                type=EdgeType.CONTAINS,
            ))

        return graph

    def _collect_files(self, directory: Path) -> List[Path]:
        """Collect supported files from directory.

        Args:
            directory: Directory path

        Returns:
            List of file paths
        """
        files = []
        for ext in self.config.supported_extensions:
            files.extend(directory.rglob(f"*{ext}"))

        skip_dirs = {
            "node_modules", ".git", "__pycache__", ".venv", "venv",
            "dist", "build", ".next", ".cache",
        }

        return [
            f for f in files
            if not any(d in f.parts for d in skip_dirs)
            and f.stat().st_size <= self.config.max_file_size
        ]

    def _build_directory_structure(
        self,
        directory: Path,
        graph: KnowledgeGraph,
    ) -> None:
        """Build directory structure nodes.

        Args:
            directory: Root directory
            graph: Knowledge graph
        """
        root_node = graph.add_node(GraphNode(
            type=NodeType.MODULE,
            name=directory.name,
            description=f"Root module: {directory.name}",
            file_path=str(directory),
        ))

        for subdir in sorted(directory.iterdir()):
            if subdir.is_dir() and not subdir.name.startswith("."):
                child_node = graph.add_node(GraphNode(
                    type=NodeType.MODULE,
                    name=subdir.name,
                    description=f"Module: {subdir.name}",
                    file_path=str(subdir),
                ))
                graph.add_edge(GraphEdge(
                    source_id=root_node.id,
                    target_id=child_node.id,
                    type=EdgeType.CONTAINS,
                ))

    async def _parse_file(
        self,
        filepath: Path,
        graph: KnowledgeGraph,
    ) -> None:
        """Parse a single file and add to graph.

        Args:
            filepath: File path
            graph: Knowledge graph
        """
        try:
            content = filepath.read_text(encoding="utf-8", errors="ignore")
        except Exception as e:
            logger.warning(f"Failed to read {filepath}: {e}")
            return

        ext = filepath.suffix

        file_node = graph.add_node(GraphNode(
            type=NodeType.FILE,
            name=filepath.name,
            description=f"File: {filepath} ({len(content)} chars)",
            file_path=str(filepath),
            metadata={
                "extension": ext,
                "size": len(content),
            },
        ))

        if ext == ".py" and self.config.enable_ast_parsing:
            self._parse_python_file(content, filepath, file_node, graph)
        elif ext in (".md", ".txt"):
            self._parse_document_file(content, filepath, file_node, graph)
        elif ext in (".json", ".yaml", ".yml", ".toml"):
            self._parse_config_file(content, filepath, file_node, graph)

    def _parse_python_file(
        self,
        content: str,
        filepath: Path,
        file_node: GraphNode,
        graph: KnowledgeGraph,
    ) -> None:
        """Parse Python file using AST.

        Args:
            content: File content
            filepath: File path
            file_node: File node
            graph: Knowledge graph
        """
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                class_node = graph.add_node(GraphNode(
                    type=NodeType.CLASS,
                    name=node.name,
                    description=f"Class: {node.name}",
                    file_path=str(filepath),
                    line_start=node.lineno,
                    line_end=node.end_lineno or node.lineno,
                    signature=f"class {node.name}",
                    metadata={"bases": [b.id if isinstance(b, ast.Name) else str(b) for b in node.bases]},
                ))
                graph.add_edge(GraphEdge(
                    source_id=file_node.id,
                    target_id=class_node.id,
                    type=EdgeType.CONTAINS,
                ))

                for item in node.body:
                    if isinstance(item, ast.FunctionDef):
                        method_node = graph.add_node(GraphNode(
                            type=NodeType.FUNCTION,
                            name=item.name,
                            description=f"Method: {node.name}.{item.name}",
                            file_path=str(filepath),
                            line_start=item.lineno,
                            line_end=item.end_lineno or item.lineno,
                            signature=self._get_function_signature(item),
                        ))
                        graph.add_edge(GraphEdge(
                            source_id=class_node.id,
                            target_id=method_node.id,
                            type=EdgeType.CONTAINS,
                        ))

            elif isinstance(node, ast.FunctionDef) and not isinstance(getattr(node, '_parent', None), ast.ClassDef):
                func_node = graph.add_node(GraphNode(
                    type=NodeType.FUNCTION,
                    name=node.name,
                    description=f"Function: {node.name}",
                    file_path=str(filepath),
                    line_start=node.lineno,
                    line_end=node.end_lineno or node.lineno,
                    signature=self._get_function_signature(node),
                ))
                graph.add_edge(GraphEdge(
                    source_id=file_node.id,
                    target_id=func_node.id,
                    type=EdgeType.CONTAINS,
                ))

        # Extract imports
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    source_name = graph.find_node_by_name(alias.name)
                    if source_name:
                        graph.add_edge(GraphEdge(
                            source_id=file_node.id,
                            target_id=source_name.id,
                            type=EdgeType.IMPORTS,
                        ))
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    source_name = graph.find_node_by_name(node.module)
                    if source_name:
                        graph.add_edge(GraphEdge(
                            source_id=file_node.id,
                            target_id=source_name.id,
                            type=EdgeType.IMPORTS,
                        ))

    def _parse_document_file(
        self,
        content: str,
        filepath: Path,
        file_node: GraphNode,
        graph: KnowledgeGraph,
    ) -> None:
        """Parse document file (Markdown, text).

        Args:
            content: File content
            filepath: File path
            file_node: File node
            graph: Knowledge graph
        """
        sections = self._split_into_sections(content)
        for i, section in enumerate(sections):
            section_node = graph.add_node(GraphNode(
                type=NodeType.SECTION,
                name=f"{filepath.stem}#section_{i}",
                description=section[:200],
                file_path=str(filepath),
                metadata={"content": section[:1000]},
            ))
            graph.add_edge(GraphEdge(
                source_id=file_node.id,
                target_id=section_node.id,
                type=EdgeType.CONTAINS,
            ))

    def _parse_config_file(
        self,
        content: str,
        filepath: Path,
        file_node: GraphNode,
        graph: KnowledgeGraph,
    ) -> None:
        """Parse configuration file.

        Args:
            content: File content
            filepath: File path
            file_node: File node
            graph: Knowledge graph
        """
        file_node.type = NodeType.CONFIG
        file_node.description = f"Config: {filepath.name}"

    def _build_cross_file_edges(self, graph: KnowledgeGraph) -> None:
        """Build edges between nodes from different files.

        Args:
            graph: Knowledge graph
        """
        functions = graph.get_nodes_by_type(NodeType.FUNCTION)
        for func in functions:
            if not func.signature:
                continue

            for other_func in functions:
                if other_func.id == func.id:
                    continue
                if other_func.name in (func.signature or func.description or ""):
                    graph.add_edge(GraphEdge(
                        source_id=func.id,
                        target_id=other_func.id,
                        type=EdgeType.CALLS,
                        weight=0.5,
                    ))

    def _split_into_sections(self, text: str) -> List[str]:
        """Split text into sections.

        Args:
            text: Text to split

        Returns:
            List of sections
        """
        sections = []
        current = []

        for line in text.split("\n"):
            if line.startswith("#") and current:
                sections.append("\n".join(current))
                current = [line]
            else:
                current.append(line)

        if current:
            sections.append("\n".join(current))

        return [s for s in sections if s.strip()]

    def _get_function_signature(self, node: ast.FunctionDef) -> str:
        """Get function signature from AST node.

        Args:
            node: AST function definition

        Returns:
            Function signature string
        """
        args = [arg.arg for arg in node.args.args]
        return f"def {node.name}({', '.join(args)})"

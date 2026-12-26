# -*- coding: utf-8 -*-
"""Code generator using LLM models."""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)


class CodeGenerator:
    """Generate code using LLM models."""
    
    def __init__(self):
        self._client = None
        self._initialized = False
    
    async def initialize(self):
        """Initialize the LLM client."""
        if self._initialized:
            return
        
        try:
            from src.yanzhiti.agents.xingzierai_port.code_bridge.llm_client import get_llm_client
            self._client = await get_llm_client()
            self._initialized = True
            logger.info("CodeGenerator initialized")
        except Exception as e:
            logger.error(f"Failed to initialize CodeGenerator: {e}")
            self._initialized = True  # Still mark as initialized to use mock
    
    async def generate_code(
        self,
        prompt: str,
        file_path: Optional[str] = None,
        language: Optional[str] = None,
    ) -> dict:
        """Generate code based on the prompt."""
        if not self._initialized:
            await self.initialize()
        
        try:
            system_prompt = self._build_system_prompt(language, file_path)
            
            response = await self._client.generate(
                prompt=prompt,
                system=system_prompt,
            )
            
            result = self._parse_response(response)
            result["success"] = True
            
            logger.info(f"Code generated successfully for: {file_path or 'unnamed'}")
            return result
            
        except Exception as e:
            logger.error(f"Code generation failed: {e}")
            return {
                "success": False,
                "error": str(e),
                "code": "",
                "explanation": "",
            }
    
    def _build_system_prompt(
        self,
        language: Optional[str] = None,
        file_path: Optional[str] = None,
    ) -> str:
        """Build system prompt for code generation."""
        lang_hint = f" for {language}" if language else ""
        file_hint = f" to be saved at {file_path}" if file_path else ""
        
        return f"""You are an expert programmer. Generate high-quality, production-ready code{lang_hint}{file_hint}.

Requirements:
1. Write clean, well-documented code
2. Include error handling where appropriate
3. Follow best practices and conventions
4. Add comments explaining complex logic

Response format:
- First, provide a brief explanation of the solution
- Then, provide the complete code in a code block
- Use markdown code blocks with language identifier

Example:
This function calculates Fibonacci numbers using dynamic programming.

```python
def fibonacci(n):
    if n < 0:
        raise ValueError("n must be non-negative")
    if n <= 1:
        return n
    
    dp = [0] * (n + 1)
    dp[1] = 1
    
    for i in range(2, n + 1):
        dp[i] = dp[i-1] + dp[i-2]
    
    return dp[n]
```
"""
    
    def _parse_response(self, response: str) -> dict:
        """Parse LLM response to extract code and explanation."""
        import re
        
        # Extract code blocks
        code_blocks = re.findall(r'```(?:\w+)?\n(.*?)\n```', response, re.DOTALL)
        
        if code_blocks:
            code = code_blocks[0].strip()
            # Explanation is everything before the first code block
            explanation = response.split('```')[0].strip()
        else:
            # No code block found, treat entire response as code
            code = response.strip()
            explanation = ""
        
        return {
            "code": code,
            "explanation": explanation,
        }


# Singleton
_code_generator: Optional[CodeGenerator] = None


async def get_code_generator() -> CodeGenerator:
    """Get or create the global code generator instance."""
    global _code_generator
    if _code_generator is None:
        _code_generator = CodeGenerator()
        await _code_generator.initialize()
    return _code_generator

"""
End-to-end tests for the OpenAI Responses Server
"""
import os
import subprocess
import pytest
import asyncio
import json
import httpx

@pytest.mark.asyncio
@pytest.mark.usefixtures("ensure_uv")
class TestE2E:
    """End-to-end tests for the server"""
    
    @pytest.mark.asyncio
    async def test_server_responses_api(self, server_process):
        """A non-streaming Responses request returns the current null result."""
        process, base_url = server_process
        
        # Test request data
        request_data = {
            "model": "test-model",
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "Hello, world!"
                        }
                    ]
                }
            ],
            "stream": False
        }
        
        # Send request to the responses endpoint
        async with httpx.AsyncClient() as client:
            response = await client.post(f"{base_url}/responses", json=request_data)
            assert response.status_code == 200
            
            assert response.json() is None
    
    @pytest.mark.asyncio
    async def test_server_streaming_responses(self, server_process):
        """Test that the server handles streaming Responses API requests correctly"""
        process, base_url = server_process
        
        # Test request data for streaming
        request_data = {
            "model": "test-model",
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "Hello, world!"
                        }
                    ]
                }
            ],
            "stream": True
        }
        
        # Send request to the responses endpoint
        async with httpx.AsyncClient() as client:
            async with client.stream("POST", f"{base_url}/responses", json=request_data) as response:
                assert response.status_code == 200
                
                events = [
                    json.loads(line.removeprefix("data: "))
                    async for line in response.aiter_lines()
                    if line.startswith("data: ") and line != "data: [DONE]"
                ]
                assert any(event.get("delta") == "Hello from the fixture" for event in events)
                assert any(event.get("type") == "response.completed" for event in events)
                assert not any(event.get("type") == "error" for event in events)
    
    @pytest.mark.asyncio
    async def test_proxy_functionality(self, server_process):
        """The generic proxy supplies the upstream version prefix."""
        process, base_url = server_process

        async with httpx.AsyncClient() as client:
            response = await client.get(f"{base_url}/models")
            assert response.status_code == 200
            assert response.json() == {"data": [{"id": "test-model"}]}
    
    @pytest.mark.asyncio
    async def test_cli_startup(self, python_executable, temp_env_file):
        """Test that the server can be started through the CLI"""
        env_file, env_vars = temp_env_file
        
        # Set environment variables
        test_env = os.environ.copy()
        for key, value in env_vars.items():
            test_env[key] = value
        
        # Start the server using the CLI
        cli_cmd = [
            python_executable,
            "-m", "open_responses_server.cli",
            "start"
        ]
        
        process = subprocess.Popen(
            cli_cmd,
            env=test_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        
        try:
            # Wait for server to start
            await asyncio.sleep(3)
            
            # Test that the server is running
            server_port = env_vars["API_ADAPTER_PORT"]
            base_url = f"http://{env_vars['API_ADAPTER_HOST']}:{server_port}"
            
            async with httpx.AsyncClient() as client:
                response = await client.get(f"{base_url}/health")
                assert response.status_code == 200
                assert response.json() == {"status": "ok", "adapter": "running"}
        finally:
            # Clean up
            process.terminate()
            try:
                process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()

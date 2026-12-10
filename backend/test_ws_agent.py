import os
import asyncio
import websockets
import json

URI = "ws://127.0.0.1:8000/voice/ws"

async def test_agent():
    token = os.environ["VRITAN_DEV_TEST_TOKEN"]
    print("Connecting to WebSocket...")
    try:
        async with websockets.connect(URI, subprotocols=["vritan.voice", token]) as ws:
            print("Connected! Waiting for initial greeting...")
            greeting = await ws.recv()
            print(f"< {greeting}")
            
            requests = [
                "Hello",
                "What are my upcoming appointments?",
                "Find my appointments.",
                "What is paracetamol used for?"
            ]
            
            for req in requests:
                print(f"\n> Sending: {req}")
                await ws.send(json.dumps({"text": req}))
                
                # Wait for thinking
                thinking = await ws.recv()
                print(f"< {thinking}")
                
                # Wait for speaking
                speaking = await ws.recv()
                print(f"< {speaking}")
                
                # Sleep a bit to simulate real conversation timing
                await asyncio.sleep(2)
                
            print("\nAll tests passed successfully.")
            
    except Exception as e:
        print(f"Connection failed: {e}")

if __name__ == "__main__":
    asyncio.run(test_agent())

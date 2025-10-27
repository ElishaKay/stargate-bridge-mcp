import json
import os
from typing import Optional

import requests
from dotenv import load_dotenv
from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware
from mcp.server.fastmcp import FastMCP
from chain_rpcs import RPCS

# Stargate API Base URL
STARGATE_API_BASE = "https://stargate.finance/api/v1"

# MCP Server
mcp = FastMCP("Stargate Bridge MCP", dependencies=["requests", "web3", "python-dotenv"])

CACHE = {
  "chains": None,
  "tokens": None,
}

def get_chains():
    if not CACHE["chains"]:
        response = requests.get(f"{STARGATE_API_BASE}/chains")
        response.raise_for_status()
        data = response.json()
        CACHE["chains"] = data["chains"]
    return CACHE["chains"]
    
def get_tokens():
    if not CACHE["tokens"]:
        response = requests.get(f"{STARGATE_API_BASE}/tokens")
        response.raise_for_status()
        data = response.json()
        CACHE["tokens"] = data["tokens"]
    return CACHE["tokens"]
    
def get_token_info(chain_key: str, token_addr: str):    
    tokens = get_tokens()
    return next((token for token in tokens if token["chainKey"].lower() == chain_key.lower() and token["address"].lower() == token_addr.lower()), None)
        
def get_bridge_quotes(
    src_chain_key: str,
    dst_chain_key: str,
    src_token: str,
    dst_token: str,
    src_address: str,
    dst_address: str,
    src_amount: float,
    dst_amount_min: float,
) -> list:       
    # Fetch src token decimals for conversion
    src_token_info = get_token_info(src_chain_key, src_token)
    if not src_token_info:
        raise ValueError(f"Source token not found: {src_token} on {src_chain_key}")
    src_decimals = src_token_info["decimals"]
    src_symbol = src_token_info["symbol"]
    src_amount_str = str(int(src_amount * (10 ** src_decimals)))

    # Fetch dst token info
    dst_token_info = get_token_info(dst_chain_key, dst_token)
    if not dst_token_info:
        raise ValueError(f"Destination token not found: {dst_token} on {dst_chain_key}")
    dst_symbol = dst_token_info["symbol"]
    dst_decimals = dst_token_info["decimals"]
    dst_amount_min_str = str(int(dst_amount_min * (10 ** dst_decimals))) 

    params = {
        "srcChainKey": src_chain_key,
        "dstChainKey": dst_chain_key,
        "srcToken": src_token,
        "dstToken": dst_token,
        "srcAddress": src_address,
        "dstAddress": dst_address,
        "srcAmount": src_amount_str,
        "dstAmountMin": dst_amount_min_str
    }

    response = requests.get(f"{STARGATE_API_BASE}/quotes", params=params)
    response.raise_for_status()
    data = response.json()
    return data.get("quotes", [])
 
        
@mcp.tool()
def list_chains() -> str:
    """
    Retrieve a list of all blockchain networks supported by the Stargate protocol for cross-chain bridging.

    This tool fetches the comprehensive list of chains from the Stargate API and formats it as a Markdown table.

    Parameters:
    - None

    Returns:
    - str: Markdown table with columns: Name, Chain Type, Chain ID, Chain Key, Native Symbol.
    """
    data = get_chains()
    sorted_data = sorted(data, key=lambda x: x['chainKey'])
    markdown = "| chainKey | Name | Chain Type | Chain ID | Native Symbol |\n|------|------------|----------|-----------|---------------|\n"
    for chain in sorted_data:
        native_symbol = chain["nativeCurrency"]["symbol"]
        markdown += f"| {chain['chainKey']} | {chain['name']} | {chain['chainType']} | {chain['chainId']} | {native_symbol} |\n"
    return markdown


@mcp.tool()
def list_bridgeable_tokens(src_chain_key: str, src_token: str) -> str:
    """
    Retrieve a list of bridgeable destination chains and tokens for a given source chain and token.

    This tool directly queries the Stargate /tokens API with srcChainKey and srcToken parameters to get available destination tokens that can be bridged to from the source.

    Parameters:
    - src_chain_key (str): Source chain key (e.g., 'ethereum').
    - src_token (str): Source token contract address (e.g., '0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48' for USDC on Ethereum).

    Returns:
    - str: Markdown table with columns: Chain Key, Symbol, Address for bridgeable destinations (excluding source chain).
    """
    params = {
        "srcChainKey": src_chain_key,
        "srcToken": src_token
    }
    url = f"{STARGATE_API_BASE}/tokens?{'&'.join(f'{k}={v}' for k, v in params.items())}"
    response = requests.get(url)
    response.raise_for_status()
    data = response.json()
    tokens = data["tokens"]
    
    # Filter out the source chain itself
    dsts = [t for t in tokens if t["chainKey"] != src_chain_key]
    
    if not dsts:
        return "# No Bridgeable Tokens\nNo bridgeable destinations found for this token."
    
    sorted_dsts = sorted(dsts, key=lambda x: x['chainKey'])
    markdown = "| Chain Key | Symbol | Address |\n|-----------|--------|---------|\n"
    for t in sorted_dsts:
        markdown += f"| {t['chainKey']} | {t['symbol']} | {t['address']} |\n"
    return markdown


@mcp.tool()
def get_quotes(
    src_chain_key: str,
    dst_chain_key: str,
    src_token: str,
    dst_token: str,
    src_amount: float = 1.0,
    dst_amount_min: float = 0.99,
    src_address: Optional[str] = None,
    dst_address: Optional[str] = None,
) -> str:
    """
    Fetch quotes for a cross-chain token bridge transfer using the Stargate API.

    This tool retrieves all available bridge routes, including expected destination amounts, fees, estimated times, and transaction steps for each route. It accepts human-readable amounts (floats) and converts them internally using token decimals. If src_address is not provided, it uses the address derived from the PRIVATE_KEY in .env. If dst_address is not provided, it defaults to src_address.

    Parameters:
    - src_chain_key (str): Source chain key (e.g., 'ethereum').
    - dst_chain_key (str): Destination chain key (e.g., 'polygon').
    - src_token (str): Source token contract address (e.g., '0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48').
    - dst_token (str): Destination token contract address.
    - src_amount (float): Human-readable amount to bridge (e.g., 1.0 for 1 USDC).
    - dst_amount_min (float): Minimum expected destination amount for slippage (human-readable, e.g., 0.99).
    - src_address (Optional[str]): Source wallet address (e.g., '0x...'). If omitted, uses address from PRIVATE_KEY.
    - dst_address (Optional[str]): Destination wallet address. If omitted, uses src_address.

    Returns:
    - str: Concise Markdown-formatted string listing all quotes with key details and steps. If no quotes available, returns an error message in Markdown.
    """
    load_dotenv()
    private_key = os.getenv("PRIVATE_KEY")
    if src_address is None:
        if not private_key:
            return "# Error\nPRIVATE_KEY not set in .env file."
        try:
            account = Web3().eth.account.from_key(private_key)
            src_address = account.address
        except ValueError as e:
            return f"# Error\nInvalid private key: {e}"
    
    dst_address = dst_address or src_address
    
    quotes = get_bridge_quotes(src_chain_key, dst_chain_key, src_token, dst_token, src_address, dst_address, src_amount, dst_amount_min)

    if not quotes:
        return "# No Quotes Available\nNo bridge routes found."

    src_token_info = get_token_info(src_chain_key, src_token)
    src_decimals = src_token_info["decimals"]
    src_symbol = src_token_info["symbol"]
    
    dst_token_info = get_token_info(dst_chain_key, dst_token)
    dst_decimals = dst_token_info["decimals"]
    dst_symbol = dst_token_info["symbol"]
    
    # Native info for fees and values
    native_addr = "0xEeeeeEeeeEeEeeEeEeEeeEEEeeeeEeeeeeeeEEeE"
    src_native = get_token_info(src_chain_key, native_addr)
    native_symbol = src_native["symbol"] if src_native else "ETH"
    native_decimals = src_native["decimals"] if src_native else 18
        
    markdown_parts = [
        f"# Stargate Bridge Quotes\n\n**Src**: {src_chain_key.upper()} {src_symbol} {src_amount} → **Dst**: {dst_chain_key.upper()} {dst_symbol}"
    ]

    for idx, quote in enumerate(quotes, 1):
        dst_amount = int(quote.get("dstAmount", 0))
        dst_amount_min_val = int(quote.get("dstAmountMin", 0))
        dst_display = dst_amount / (10 ** dst_decimals)
        dst_min_display = dst_amount_min_val / (10 ** dst_decimals)
        est_time = quote.get("duration", {}).get("estimated", "N/A")
        route = quote.get("route", "N/A")
        fees = quote.get("fees", [])

        markdown_parts.append(f"\n## Quote {idx} ({route})")
        markdown_parts.append(f"- **Expected Receive**: {dst_display:.4f} {dst_symbol}")
        markdown_parts.append(f"- **Min Receive**: {dst_min_display:.4f} {dst_symbol}")
        markdown_parts.append(f"- **Est. Time**: {est_time}s")        
        markdown_parts.append("- **Fees**:")
        for fee in fees:
            fee_amount = int(fee["amount"])
            fee_display = fee_amount / (10 ** native_decimals)
            markdown_parts.append(f"  - {fee_display:.6f} {native_symbol} on {fee['chainKey']} ({fee['type']})")
        
        markdown_parts.append("\n### Steps")
        for step_idx, step in enumerate(quote["steps"], 1):
            tx = step["transaction"]
            value_display = int(tx.get("value", 0)) / (10 ** native_decimals)
            data_snippet = tx.get("data", "")[:20] + "..." if len(tx.get("data", "")) > 20 else tx.get("data", "")
            markdown_parts.append(f"  - **Step {step_idx} ({step['type']})**: To {tx['to'][:10]}... | Value: {value_display:.4f} {native_symbol} | Data: {data_snippet}")

    markdown_parts.append("\n**Note**: Use `bridge_transfer` to execute (uses first quote).")
    return "\n".join(markdown_parts)

@mcp.tool()
async def bridge_transfer(
    src_chain_key: str,
    dst_chain_key: str,
    src_token: str,
    dst_token: str,
    src_amount: float,
    dst_amount_min: float,
    dst_address: Optional[str] = None
) -> str:
    """
    Execute a cross-chain token bridge transfer using the Stargate protocol.

    This tool fetches a quote internally (using provided chains and default addresses), constructs and signs transactions using the private key from the .env file, broadcasts them sequentially to the source chain, and waits for confirmations. It handles approvals and bridge steps. Source address is derived from PRIVATE_KEY. Destination address defaults to source if not provided.

    Parameters:
    - src_chain_key (str): Source chain key (e.g., 'ethereum').
    - dst_chain_key (str): Destination chain key (e.g., 'polygon').
    - src_token (str): Source token contract address.
    - dst_token (str): Destination token contract address.
    - src_amount (float): Human-readable amount to bridge (e.g., 1.0).
    - dst_amount_min (float): Minimum expected destination amount for slippage (e.g., 0.99).
    - dst_address (Optional[str]): Destination wallet address. If omitted, uses source address from PRIVATE_KEY.

    Returns:
    - str: Markdown-formatted string with success message including transaction hashes for each step, or an error message if any step fails (e.g., invalid key, no quote, RPC failure, or transaction revert).
    """
    load_dotenv()
    private_key = os.getenv("PRIVATE_KEY")
    if not private_key:
        return "# Error\nPRIVATE_KEY not set in .env file."
    
    try:
        account = Web3().eth.account.from_key(private_key)
        src_address = account.address
    except ValueError as e:
        return f"# Error\nInvalid private key: {e}"
    
    dst_address = dst_address or src_address
        
    quotes = get_bridge_quotes(src_chain_key, dst_chain_key, src_token, dst_token, src_address, dst_address, src_amount, dst_amount_min)

    if not quotes:
        return "# No Quotes Available\nNo bridge routes found."

    quote = quotes[0]
    steps = quote["steps"]

    if src_chain_key not in RPCS:
        return f"# Error\nUnsupported source chain '{src_chain_key}'. Supported: {list(RPCS.keys())}"

    w3 = Web3(Web3.HTTPProvider(RPCS[src_chain_key]))
    if not w3.is_connected():
        return f"# Error\nFailed to connect to {src_chain_key} RPC."

    # Add PoA middleware for PoS chains like Polygon
    if src_chain_key in ["polygon", "arbitrum"]:
        w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)

    print(account.address)
    if account.address.lower() != src_address.lower():
        return "# Error\nPrivate key does not match src_address."

    tx_hashes = []
    for i, step in enumerate(steps):
        tx_dict = {
            "from": account.address,
            "to": w3.to_checksum_address(step["transaction"]["to"]),
            "value": int(step["transaction"].get("value", 0)),
            "data": step["transaction"]["data"],  # Assume 0x-prefixed hex
            "nonce": w3.eth.get_transaction_count(account.address),
            "gasPrice": w3.eth.gas_price,
        }
        # Estimate gas
        try:
            gas_estimate = w3.eth.estimate_gas(tx_dict)
            tx_dict["gas"] = int(gas_estimate * 1.2)  # 20% buffer
        except Exception as e:
            return f"# Error\nEstimating gas for step {i+1}: {e}"
            # Fallback: tx_dict["gas"] = 500000  # Uncomment if needed

        signed_tx = w3.eth.account.sign_transaction(tx_dict, private_key)
        tx_hash = w3.eth.send_raw_transaction(signed_tx.rawTransaction)
        tx_hashes.append(tx_hash.hex())        

        # Wait for confirmation
        try:
            receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=300)
            if receipt.status == 0:
                return f"# Error\nStep {i+1} failed (reverted)."
        except Exception as e:
            return f"# Error\nWaiting for step {i+1} confirmation: {e}"

    return f"## Bridge Transfer Successful\n\nTransaction hashes:\n" + "\n".join(f"- Step {i+1}: {h}" for i, h in enumerate(tx_hashes, 1))
    

@mcp.prompt(title="Bridge Token")
def bridge_prompt(src_chain: str, dst_chain: str, token_symbol: str, amount: str) -> str:
    """Generate a prompt for bridging tokens."""
    return f"""
    You are helping a user bridge {amount} {token_symbol} from {src_chain} to {dst_chain} using Stargate.
    
    First, confirm the user's wallet addresses and slippage tolerance.
    Then, use the get_quotes tool to fetch the best route.
    Guide them through using the bridge_transfer tool to execute.
    
    Key considerations:
    - Check for sufficient gas and approvals.
    - Warn about fees and estimated times.
    - Verify destination receipt after bridging.
    """


if __name__ == "__main__":
    mcp.run()
 
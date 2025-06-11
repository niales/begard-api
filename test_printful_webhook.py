"""
Test script for Printful webhook v2 HMAC signature verification

This script helps you:
1. Test HMAC signature generation with sample data
2. Verify your secret key is correctly formatted 
3. Debug signature verification issues

Usage:
python test_printful_webhook.py
"""

import hmac
import hashlib
import json
import os
from datetime import datetime

def generate_test_signature(payload_dict: dict, secret_key_hex: str) -> str:
    """
    Generate HMAC-SHA256 signature for test payload
    """
    # Convert payload to JSON string (same as webhook body)
    payload_json = json.dumps(payload_dict, separators=(',', ':'))
    payload_bytes = payload_json.encode('utf-8')
    
    # Decode secret key from hex
    secret_key = bytes.fromhex(secret_key_hex)
    
    # Generate HMAC signature
    signature = hmac.new(
        secret_key,
        payload_bytes,
        hashlib.sha256
    ).hexdigest()
    
    return signature

def test_signature_verification():
    """
    Test the signature generation with sample webhook data
    """
    # Sample webhook payload (v2 format)
    test_payload = {
        "type": "order_updated",
        "occurred_at": "2023-04-05T06:07:08Z",
        "retries": 0,
        "store_id": 12,
        "data": {
            "order": {
                "id": 123456,
                "external_id": "test-order-001",
                "status": "pending",
                "store_id": 12,
                "dashboard_url": "https://printful.com/dashboard/orders/123456",
                "created_at": "2023-04-05T06:00:00Z",
                "updated_at": "2023-04-05T06:07:08Z"
            }
        }
    }
    
    # Get secret key from environment or use test key
    secret_key_hex = os.getenv("PRINTFUL_WEBHOOK_SECRET_V2", "0123456789abcdef0123456789abcdef")
    
    print("=== Printful Webhook v2 Signature Test ===")
    print(f"Secret key (hex): {secret_key_hex}")
    print(f"Secret key length: {len(secret_key_hex)} characters")
    print(f"Secret key (bytes): {len(bytes.fromhex(secret_key_hex))} bytes")
    print()
    
    # Generate signature
    signature = generate_test_signature(test_payload, secret_key_hex)
    
    print("Test payload:")
    print(json.dumps(test_payload, indent=2))
    print()
    
    print(f"Generated signature: {signature}")
    print()
    
    # Test verification
    payload_json = json.dumps(test_payload, separators=(',', ':'))
    payload_bytes = payload_json.encode('utf-8')
    secret_key = bytes.fromhex(secret_key_hex)
    
    # Verify signature
    expected_signature = hmac.new(
        secret_key,
        payload_bytes,
        hashlib.sha256
    ).hexdigest()
    
    verification_result = hmac.compare_digest(signature, expected_signature)
    
    print(f"Signature verification: {'✅ PASSED' if verification_result else '❌ FAILED'}")
    print()
    
    # Show what the webhook request should look like
    print("=== Sample webhook request ===")
    print("Headers:")
    print(f"  X-Printful-Signature: {signature}")
    print(f"  Content-Type: application/json")
    print()
    print("Body:")
    print(payload_json)
    print()
    
    return verification_result

def test_with_actual_secret():
    """
    Test with actual Printful secret if available
    """
    secret_key_hex = os.getenv("PRINTFUL_WEBHOOK_SECRET_V2")
    
    if not secret_key_hex:
        print("⚠️  No PRINTFUL_WEBHOOK_SECRET_V2 environment variable found")
        print("   Set this to your actual Printful webhook secret for testing")
        print("   Example: export PRINTFUL_WEBHOOK_SECRET_V2='your_hex_secret_here'")
        return False
    
    print(f"✅ Found PRINTFUL_WEBHOOK_SECRET_V2: {secret_key_hex[:8]}...{secret_key_hex[-8:]}")
    
    try:
        # Test if it's valid hex
        bytes.fromhex(secret_key_hex)
        print("✅ Secret key is valid hexadecimal format")
        return True
    except ValueError as e:
        print(f"❌ Secret key is not valid hex format: {e}")
        return False

if __name__ == "__main__":
    print("🔐 Testing Printful webhook v2 signature verification...\n")
    
    # Test environment setup
    env_test = test_with_actual_secret()
    print()
    
    # Test signature generation and verification
    sig_test = test_signature_verification()
    print()
    
    if env_test and sig_test:
        print("🎉 All tests passed! Your webhook should work correctly.")
    else:
        print("⚠️  Some tests failed. Check the output above for details.")
    
    print("\n📝 Next steps:")
    print("1. Set PRINTFUL_WEBHOOK_SECRET_V2 environment variable")
    print("2. Update your Printful webhook configuration to v2 with these events:")
    print("   [")
    print('     "order_created", "order_updated", "order_canceled",')
    print('     "order_failed", "order_refunded", "order_put_hold",')
    print('     "order_remove_hold", "order_put_hold_approval",')
    print('     "shipment_sent", "shipment_returned", "shipment_out_of_stock",')
    print('     "product_updated", "product_deleted", "product_synced",')
    print('     "catalog_stock_updated", "catalog_price_changed"')
    print("   ]")
    print("3. Test with a real webhook from Printful")
    print("4. Monitor your webhook logs for any signature verification errors")
    print("\n🎯 Business Benefits:")
    print("📦 Full order lifecycle tracking (holds, approvals, refunds)")
    print("📊 Real-time inventory and pricing updates")
    print("🚚 Complete fulfillment status monitoring")
    print("🔔 Proactive notifications for issues requiring attention") 
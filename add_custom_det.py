
import requests
import uuid
from xml.sax.saxutils import escape
from getpass import getpass

BASE_URL = "https://api.finvu.in"

# ---------------------------------
# CUSTOM CUSTOMER DETAILS
# ---------------------------------

name = input("Customer name: ").strip()
mobile = input("Your accessible mobile number: ").strip()
email = input("Email address: ").strip()

# Test-only identifiers. Do not use real PAN/Aadhaar.
pan = "ABCDE1234F"
aadhar = "000000000000"

account_no = "TEST" + uuid.uuid4().hex[:10].upper()
account_ref = "REF" + uuid.uuid4().hex[:10].upper()

# ---------------------------------
# HELPER
# ---------------------------------

def post_xml(endpoint, payload):
    response = requests.post(
        BASE_URL + endpoint,
        data=payload.encode("utf-8"),
        headers={
            "Content-Type": "application/xml",
            "Accept": "application/xml"
        },
        timeout=30
    )

    print(f"\nHTTP Status: {response.status_code}")
    print(response.text)

    response.raise_for_status()
    return response


# ---------------------------------
# STEP 1: CREATE CUSTOMER ACCOUNT
# ---------------------------------

account_xml = f"""
<UserAccountInfo>
    <UserAccount
        accountRefNo="{escape(account_ref)}"
        accountNo="{escape(account_no)}"
        accountTypeEnum="SAVINGS"
        FIType="DEPOSIT">

        <Identifiers
            pan="{pan}"
            mobile="{escape(mobile)}"
            email="{escape(email)}"
            aadhar="{aadhar}">
        </Identifiers>

    </UserAccount>
</UserAccountInfo>
"""

print("\nCreating Finvu sandbox account...")

post_xml("/Accounts/add", account_xml)

# ---------------------------------
# STEP 2: CREATE FINANCIAL DATA
# ---------------------------------

account_data = f"""
<Account
    xmlns="http://api.rebit.org.in/FISchema/deposit"
    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
    linkedAccRef="{account_ref}"
    maskedAccNumber="XXXXXX{account_no[-4:]}"
    version="1.0"
    type="deposit">

    <Profile>
        <Holders type="SINGLE">
            <Holder
                name="{escape(name)}"
                dob="2000-01-15"
                mobile="{escape(mobile)}"
                nominee="NOT-REGISTERED"
                email="{escape(email)}"
                pan="{pan}"
                ckycCompliance="true"/>
        </Holders>
    </Profile>

    <Summary
        currentBalance="78800.00"
        currency="INR"
        balanceDateTime="2026-12-07T12:00:00+05:30"
        type="SAVINGS"
        branch="Chennai"
        ifscCode="SBIN0001234"
        openingDate="2024-01-01"
        status="ACTIVE"/>

    <Transactions
        startDate="2026-11-01"
        endDate="2026-11-05">

        <Transaction
            txnId="TXN001"
            type="CREDIT"
            mode="OTHERS"
            amount="60000.00"
            currentBalance="107500.00"
            transactionTimestamp="2026-11-01T10:00:00"
            valueDate="2026-11-01"
            narration="MONTHLY SALARY CREDIT"
            reference="SAL001"/>

        <Transaction
            txnId="TXN002"
            type="DEBIT"
            mode="OTHERS"
            amount="25000.00"
            currentBalance="82500.00"
            transactionTimestamp="2026-11-02T11:00:00"
            valueDate="2026-11-02"
            narration="HOUSE RENT"
            reference="RENT001"/>

        <Transaction
            txnId="TXN003"
            type="DEBIT"
            mode="UPI"
            amount="1250.00"
            currentBalance="81250.00"
            transactionTimestamp="2026-11-04T13:00:00"
            valueDate="2026-11-04"
            narration="UPI PAYMENT"
            reference="UPI001"/>

        <Transaction
            txnId="TXN004"
            type="DEBIT"
            mode="OTHERS"
            amount="2450.00"
            currentBalance="78800.00"
            transactionTimestamp="2026-11-05T16:00:00"
            valueDate="2026-11-05"
            narration="GROCERY PURCHASE"
            reference="SHOP001"/>

    </Transactions>
</Account>
"""

transaction_xml = f"""
<UserAccountTrans>
    <UserAccount>
        <accountRefNo>{account_ref}</accountRefNo>
        <accountNo>{account_no}</accountNo>
        <FIType>DEPOSIT</FIType>
        <accountTypeEnum>SAVINGS</accountTypeEnum>
        <accountData><![CDATA[{account_data}]]></accountData>
    </UserAccount>
</UserAccountTrans>
"""

print("\nUploading financial information...")

post_xml("/Accounts/Transaction/add", transaction_xml)

print("\n========== FINVU SETUP COMPLETE ==========")
print("Account Number:", account_no)
print("Account Reference:", account_ref)
print("Mobile:", mobile)
print("VUA candidate:", mobile + "@finvu")
print("Balance: INR 78,800")
print("Transactions: 4")
print("==========================================")

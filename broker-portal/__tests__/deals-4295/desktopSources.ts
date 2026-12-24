/**
 * BACKLOG-4295: where each reused text lives in the Keepr desktop app: [file from the repo root, the desktop's code].
 * ">text<" is the text of an element, however its lines are broken. desktop-wording.test.ts fails when the desktop's
 * string changes or moves away, and when the registry's text is not that string.
 */
export const DESKTOP_SOURCES: Record<string, readonly [file: string, snippet: string]> = {
  deals_search: ['src/components/transaction/components/TransactionsToolbar.tsx', 'placeholder="Search by address..."'],
  deals_field_closing: ['src/components/transactionDates/TransactionDatesFields.tsx', 'text="Closing Date"'],
  deals_saved_online: ['src/components/settings/cloudSync/keeprCloudCopy.ts', 'statusOn: "Saved online"'],
  deals_status_active: ['src/components/transaction/components/TransactionMobileCard.tsx', 'label: "Active"'],
  deals_status_pending: ['src/components/transaction/components/TransactionMobileCard.tsx', 'label: "Pending"'],
  deals_status_closed: ['src/components/transaction/components/TransactionMobileCard.tsx', 'label: "Closed"'],
  deals_saved_at: ['src/components/settings/cloudSync/keeprCloudCopy.ts', '`Saved online · last saved ${ago}`'],
  deals_key_contacts: ['src/components/transactionDetailsModule/components/TransactionDetailsTab.tsx', '>Key Contacts<'],
  deals_contacts_empty: ['src/components/transactionDetailsModule/components/TransactionDetailsTab.tsx', '>No contacts assigned</p>'],
  deals_checklist_empty: ['src/components/transactionDetailsModule/components/checklist/ChecklistTemplateChooser.tsx', '>No checklist added yet.</p>'],
  deals_checklist_private: ['src/components/transactionDetailsModule/components/checklist/MyItemsSection.tsx', '>Private<'],
  deals_sign_in: ['src/components/Login.tsx', '>Sign in</span>'],
  deals_type_listing: ['src/constants/transactionTypes.ts', 'purchase: "Listing"'],
  deals_type_sale: ['src/constants/transactionTypes.ts', 'sale: "Sale"'],
  deals_type_other: ['src/components/transactionDetailsModule/components/TransactionDetailsTab.tsx', 'label: "Other"'],
  deals_contact_primary: ['src/components/transactionDetailsModule/components/TransactionDetailsTab.tsx', '>Primary<'],
  deals_contact_deleted: ['src/components/shared/ContactTombstonePill.tsx', 'label: "Deleted contact"'],
  deals_contact_no_name: ['src/utils/contactDisplayLabel.ts', 'NO_NAME_PLACEHOLDER = "No name"'],
  deals_item_due: ['src/components/transactionDetailsModule/components/checklist/cloud/cloudTodoCopy.ts', '`Due ${shortDay}`'],
  deals_my_items_line: ['src/components/transactionDetailsModule/components/checklist/MyItemsSection.tsx', '"Only you see this. Not sent to the broker, not exported."'],
  deals_role_client_purchase: ['src/utils/transactionRoleUtils.ts', '"purchase") return "Seller (Client)"'],
  deals_role_client_sale: ['src/utils/transactionRoleUtils.ts', '"sale") return "Buyer (Client)"'],
  deals_role_client: ['src/constants/contactRoles.ts', '[SPECIFIC_ROLES.CLIENT]: "Client (Buyer/Seller)"'],
  deals_role_agent: ['src/constants/contactRoles.ts', '[SPECIFIC_ROLES.AGENT]: "Agent"'],
  deals_role_buyers_agent: ['src/constants/contactRoles.ts', 'buyer_agent: "Buyer\'s Agent"'],
  deals_role_listing_agent: ['src/constants/contactRoles.ts', 'seller_agent: "Listing Agent"'],
  deals_role_co_agent: ['src/constants/contactRoles.ts', '[SPECIFIC_ROLES.CO_AGENT]: "Co-Agent"'],
  deals_role_mortgage_broker: ['src/constants/contactRoles.ts', '[SPECIFIC_ROLES.MORTGAGE_BROKER]: "Lender (Mortgage Broker)"'],
  deals_role_transaction_coordinator: ['src/constants/contactRoles.ts', '[SPECIFIC_ROLES.TRANSACTION_COORDINATOR]: "Transaction Coordinator (TC)"'],
  deals_role_hoa_management: ['src/constants/contactRoles.ts', '[SPECIFIC_ROLES.HOA_MANAGEMENT]: "HOA Management"'],
  deals_role_unknown: ['src/components/transactionDetailsModule/components/TransactionDetailsTab.tsx', '"Unknown Role"'],
};

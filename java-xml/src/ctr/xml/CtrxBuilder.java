package ctr.xml;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.regex.Pattern;

/**
 * Renders the FinCEN CTRX batch XML. A line-by-line port of ctr_fincen_xml.build_ctrx_xml (Python), which stays the reference:
 * tests/test_java_xml_builder.py requires byte-identical output on the fixtures.
 *
 * Input is a JSON request written by Python (ctr_fincen_xml_java.build_request): the CTR decisions, the source records (parties,
 * transactions, accounts, branches), the filer configuration and the filing date. Deciding WHICH cases are reportable, loading
 * the source data and the ledger all stay in Python; this class only renders and counts.
 */
public final class CtrxBuilder {
    static final String FC2 = "www.fincen.gov/base";
    static final String XSI = "http://www.w3.org/2001/XMLSchema-instance";
    static final String SCHEMA_LOCATION = "www.fincen.gov/base https://www.fincen.gov/system/files/schema/base/EFL_CTRXBatchSchema.xsd";
    static final Map<String, String> ROLE_TO_PARTY_TYPE = Map.of("2a", "50", "2b", "17", "2c", "23", "2d", "58");
    static final Map<String, String> CASH_IN = Map.of("Deposit", "55", "LoanPayment", "46", "CashierCheckPurchase", "12");
    static final Map<String, String> CASH_OUT = Map.of("Withdrawal", "56", "CheckCashing", "13");
    static final Map<String, String> TIN_TYPE = Map.of("SSN", "1", "ITIN", "1", "EIN", "2", "TIN", "9", "FOREIGN", "9");
    static final Map<String, String> CHANNEL_INDICATORS = Map.of(
        "atm", "ATMIndicator", "nightdeposit", "NightDepositIndicator", "armoredcar", "ArmoredCarServiceIndicator",
        "maildeposit", "MailDepositShipmentIndicator", "sharedbranching", "SharedBranchingIndicator");
    static final BigDecimal THRESHOLD = new BigDecimal("10000");

    public record Output(String xml, String metadataJson) {}

    private int seq = 0;
    private int next() { return ++seq; }

    // ------------------------------------------------------------------ small helpers (same semantics as the Python ones)
    static String get(Map<String, Object> m, String k) { return Json.text(m.get(k)); }
    /** Python `a or b or c`: first non-empty value. */
    static String or(Map<String, Object> m, String... keys) {
        for (String k : keys) { String v = get(m, k); if (!v.isEmpty()) return v; }
        return "";
    }
    static String cut(String s, int n) {
        int[] cps = s.codePoints().toArray();
        return cps.length <= n ? s : new String(cps, 0, n);
    }
    static String digits(String s) { return s == null ? "" : s.replaceAll("\\D", ""); }
    static String alnum(String s) { return s == null ? "" : s.replaceAll("[^A-Za-z0-9]", ""); }
    static String yyyymmdd(String iso) { return LocalDate.parse(iso).toString().replace("-", ""); }
    static String wholeDollars(BigDecimal v) { return v.signum() <= 0 ? "" : v.setScale(0, RoundingMode.CEILING).toPlainString(); }
    static String filingTin(String raw, String partyId) {
        String d = digits(raw);
        return d.length() == 9 ? d : syntheticNumericId("tin:" + partyId + ":" + raw, 9);
    }
    static String filingPhone(String raw) { return cut(digits(raw), 16); }
    static String filingZip(String raw) { return cut(alnum(raw), 9); }

    static String syntheticNumericId(String seed, int length) {
        try {
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(seed.getBytes(StandardCharsets.UTF_8));
            StringBuilder hex = new StringBuilder();
            for (byte b : hash) hex.append(String.format("%02x", b));
            StringBuilder digitsOut = new StringBuilder();
            for (char c : hex.toString().toCharArray()) digitsOut.append(Character.digit(c, 16) % 10);
            String padded = cut(digitsOut + "0".repeat(length), length);
            return padded.charAt(0) == '0' ? "9" + padded.substring(1) : padded;
        } catch (java.security.NoSuchAlgorithmException e) { throw new IllegalStateException(e); }
    }

    static String[] idTypeCode(String raw) {
        String v = raw == null ? "" : raw.toLowerCase();
        if (v.contains("driver") || v.contains("state id")) return new String[] {"5", ""};
        if (v.contains("passport")) return new String[] {"6", ""};
        if (v.contains("alien")) return new String[] {"7", ""};
        return new String[] {"999", cut(raw == null || raw.isEmpty() ? "Other identification" : raw, 50)};
    }

    static String[] txTypeCode(Map<String, Object> tx) {
        String type = get(tx, "transaction_type");
        if ("cash-in".equals(get(tx, "direction"))) {
            String code = CASH_IN.getOrDefault(type, "997");
            return new String[] {code, code.equals("997") ? (type.isEmpty() ? "Other cash in" : type) : ""};
        }
        String code = CASH_OUT.getOrDefault(type, "998");
        return new String[] {code, code.equals("998") ? (type.isEmpty() ? "Other cash out" : type) : ""};
    }

    static String normaliseChannel(String v) {
        StringBuilder b = new StringBuilder();
        for (char c : v.toLowerCase().toCharArray()) if (Character.isLetterOrDigit(c)) b.append(c);
        return b.toString();
    }

    // ------------------------------------------------------------------ xml pieces
    private void partyNameOrg(XmlNode parent, String fullName) {
        XmlNode name = parent.add("fc2:PartyName", null, next());
        name.add("fc2:PartyNameTypeCode", "L", null);
        name.add("fc2:RawPartyFullName", fullName, null);
    }

    private void address(XmlNode parent, Map<String, Object> r) {
        XmlNode a = parent.add("fc2:Address", null, next());
        String city = or(r, "city", "city_name").strip();
        String country = or(r, "country", "country_code").strip();
        String state = or(r, "state", "region_code").strip();
        String street = or(r, "address", "street", "street_text").strip();
        String zip = filingZip(or(r, "zip", "postal_code"));
        if (city.isEmpty()) a.add("fc2:CityUnknownIndicator", "Y", null);
        if (country.isEmpty()) a.add("fc2:CountryCodeUnknownIndicator", "Y", null);
        if (!city.isEmpty()) a.add("fc2:RawCityText", city, null);
        if (!country.isEmpty()) a.add("fc2:RawCountryCodeText", country, null);
        if (!state.isEmpty()) a.add("fc2:RawStateCodeText", state, null);
        if (!street.isEmpty()) a.add("fc2:RawStreetAddress1Text", street, null);
        if (!zip.isEmpty()) a.add("fc2:RawZIPCode", zip, null);
        if ((country.equals("US") || country.equals("CA") || country.equals("MX")) && state.isEmpty()) a.add("fc2:StateCodeUnknownIndicator", "Y", null);
        if (street.isEmpty()) a.add("fc2:StreetAddressUnknownIndicator", "Y", null);
        if (zip.isEmpty()) a.add("fc2:ZIPCodeUnknownIndicator", "Y", null);
    }

    private void phone(XmlNode parent, String phone, String extension) {
        XmlNode n = parent.add("fc2:PhoneNumber", null, next());
        if (!extension.isEmpty()) n.add("fc2:PhoneNumberExtensionText", extension, null);
        n.add("fc2:PhoneNumberText", phone, null);
    }

    private void identification(XmlNode parent, String number, String typeCode, boolean tinUnknown, String issuerCountry, String issuerState, String otherText) {
        XmlNode n = parent.add("fc2:PartyIdentification", null, next());
        if (!issuerCountry.isEmpty()) n.add("fc2:OtherIssuerCountryText", issuerCountry, null);
        if (!issuerState.isEmpty()) n.add("fc2:OtherIssuerStateText", issuerState, null);
        if (!otherText.isEmpty()) n.add("fc2:OtherPartyIdentificationTypeText", otherText, null);
        if (!number.isEmpty()) n.add("fc2:PartyIdentificationNumberText", number, null);
        if (!typeCode.isEmpty()) n.add("fc2:PartyIdentificationTypeCode", typeCode, null);
        if (tinUnknown) n.add("fc2:TINUnknownIndicator", "Y", null);
    }

    private void identification(XmlNode parent, String number, String typeCode) { identification(parent, number, typeCode, false, "", "", ""); }

    // ------------------------------------------------------------------ build
    public Output build(Map<String, Object> request) {
        Map<String, Object> filer = Json.obj(request.get("filer"));
        Map<String, Map<String, Object>> parties = index(request.get("parties"), "party_id");
        Map<String, Map<String, Object>> transactions = index(request.get("transactions"), "transaction_id");
        Map<String, Map<String, Object>> accounts = index(request.get("accounts"), "account_id");
        Map<String, Map<String, Object>> branches = index(request.get("branches"), "branch_id");
        String filingIso = Json.text(request.get("filingDate"));

        List<Map<String, Object>> reportable = new ArrayList<>();
        for (Object d : Json.list(request.get("decisions"))) if (Boolean.TRUE.equals(Json.obj(d).get("ctrRequired"))) reportable.add(Json.obj(d));
        List<String> dates = new ArrayList<>();
        for (Map<String, Object> d : reportable) dates.add(get(d, "businessDate"));
        if (dates.isEmpty()) dates.add(filingIso);
        String coverageBegin = yyyymmdd(dates.stream().min(Comparator.naturalOrder()).get());
        String coverageEnd = yyyymmdd(dates.stream().max(Comparator.naturalOrder()).get());
        String filingDate = yyyymmdd(filingIso);

        XmlNode root = new XmlNode("fc2:EFilingBatchXML");
        root.attrs.put("xmlns:fc2", FC2);
        root.attrs.put("xmlns:xsi", XSI);
        root.attrs.put("xsi:schemaLocation", SCHEMA_LOCATION);
        root.add("fc2:FormTypeCode", "CTRX", null);

        List<String> activityMap = new ArrayList<>();
        long totalDetailAmount = 0;
        int partyCount = 0;
        Map<String, Object> institution = Json.obj(filer.get("reportingInstitution"));

        for (Map<String, Object> decision : reportable) {
            int activitySeq = next();
            XmlNode activity = root.add("fc2:Activity", null, activitySeq);
            boolean amends = Boolean.TRUE.equals(decision.get("amendsPrior"));
            String prior = get(decision, "priorBsaId");
            if (amends && !prior.isEmpty()) activity.add("fc2:EFilingPriorDocumentNumber", prior, null);
            activity.add("fc2:FilingDateText", filingDate, null);
            XmlNode association = activity.add("fc2:ActivityAssociation", null, next());
            if (amends) {
                association.add("fc2:CorrectsAmendsPriorReportIndicator", "Y", null);
                association.add("fc2:FinCENDirectBackFileIndicator", null, null);
                association.add("fc2:InitialReportIndicator", null, null);
            } else {
                association.add("fc2:CorrectsAmendsPriorReportIndicator", null, null);
                association.add("fc2:FinCENDirectBackFileIndicator", null, null);
                association.add("fc2:InitialReportIndicator", "Y", null);
            }

            Map<String, Object> transmitter = Json.obj(filer.get("transmitter"));
            XmlNode party = activity.add("fc2:Party", null, next());
            partyCount++;
            party.add("fc2:ActivityPartyTypeCode", "35", null);
            party.add("fc2:EFilingCoverageBeginningDateText", coverageBegin, null);
            party.add("fc2:EFilingCoverageEndDateText", coverageEnd, null);
            partyNameOrg(party, get(transmitter, "legalName"));
            address(party, transmitter);
            phone(party, get(transmitter, "phone"), "");
            identification(party, get(transmitter, "tin"), "4");
            identification(party, get(filer, "transmitterControlCode"), "28");

            XmlNode contact = activity.add("fc2:Party", null, next());
            partyCount++;
            contact.add("fc2:ActivityPartyTypeCode", "37", null);
            contact.add("fc2:EFilingCoverageBeginningDateText", coverageBegin, null);
            contact.add("fc2:EFilingCoverageEndDateText", coverageEnd, null);
            partyNameOrg(contact, get(filer, "transmitterContactName"));

            XmlNode reporting = activity.add("fc2:Party", null, next());
            partyCount++;
            reporting.add("fc2:ActivityPartyTypeCode", "30", null);
            reporting.add("fc2:PrimaryRegulatorTypeCode", get(institution, "primaryRegulatorTypeCode"), null);
            partyNameOrg(reporting, get(institution, "legalName"));
            address(reporting, institution);
            identification(reporting, get(institution, "ein"), "2");
            identification(reporting, get(institution, "rssd"), "14");
            reporting.add("fc2:OrganizationClassificationTypeSubtype", null, next()).add("fc2:OrganizationTypeID", get(institution, "organizationTypeId"), null);

            Map<String, Object> assistance = Json.obj(filer.get("contactForAssistance"));
            XmlNode office = activity.add("fc2:Party", null, next());
            partyCount++;
            office.add("fc2:ActivityPartyTypeCode", "8", null);
            partyNameOrg(office, get(assistance, "legalName"));
            phone(office, get(assistance, "phone"), get(assistance, "phoneExtension"));

            List<Map<String, Object>> caseTx = new ArrayList<>();
            for (Object id : Json.list(decision.get("transactionIds"))) caseTx.add(transactions.get(Json.text(id)));
            TreeMap<String, BigDecimal[]> locationTotals = new TreeMap<>();
            for (Map<String, Object> tx : caseTx) {
                BigDecimal amount = new BigDecimal(get(tx, "currency_amount"));
                BigDecimal[] t = locationTotals.computeIfAbsent(get(tx, "branch_id"), k -> new BigDecimal[] {BigDecimal.ZERO, BigDecimal.ZERO});
                if ("cash-in".equals(get(tx, "direction"))) t[0] = t[0].add(amount); else t[1] = t[1].add(amount);
            }
            BigDecimal cashInTotal = new BigDecimal(get(decision, "totalCashIn"));
            BigDecimal cashOutTotal = new BigDecimal(get(decision, "totalCashOut"));
            boolean recordIn = cashInTotal.compareTo(THRESHOLD) > 0;
            boolean recordOut = cashOutTotal.compareTo(THRESHOLD) > 0;

            for (Map.Entry<String, BigDecimal[]> e : locationTotals.entrySet()) {
                Map<String, Object> branch = branches.get(e.getKey());
                XmlNode location = activity.add("fc2:Party", null, next());
                partyCount++;
                location.add("fc2:ActivityPartyTypeCode", "34", null);
                location.add("fc2:IndividualEntityCashInAmountText", recordIn && e.getValue()[0].signum() > 0 ? wholeDollars(e.getValue()[0]) : null, null);
                location.add("fc2:IndividualEntityCashOutAmountText", recordOut && e.getValue()[1].signum() > 0 ? wholeDollars(e.getValue()[1]) : null, null);
                location.add("fc2:PrimaryRegulatorTypeCode", get(institution, "primaryRegulatorTypeCode"), null);
                partyNameOrg(location, get(branch, "name"));
                address(location, branch);
                identification(location, get(institution, "ein"), "2");
                identification(location, get(institution, "rssd"), "14");
                location.add("fc2:OrganizationClassificationTypeSubtype", null, next()).add("fc2:OrganizationTypeID", get(institution, "organizationTypeId"), null);
            }

            for (Object ro : Json.list(decision.get("parties"))) {
                Map<String, Object> role = Json.obj(ro);
                String partyId = get(role, "partyId");
                Map<String, Object> rec = parties.get(partyId);
                XmlNode person = activity.add("fc2:Party", null, next());
                partyCount++;
                boolean entity = get(rec, "party_type").toLowerCase().equals("entity");
                String gender = get(rec, "gender_code").strip().toUpperCase();
                String birth = or(rec, "date_of_birth", "birth_or_formed_on").strip();
                String lastName = (entity ? get(rec, "legal_name") : or(rec, "last_name", "family_name")).strip();
                String firstName = or(rec, "first_name", "given_name").strip();
                String middle = get(rec, "middle_name").strip();
                String suffix = get(rec, "name_suffix").strip();
                BigDecimal roleIn = new BigDecimal(get(role, "cashIn"));
                BigDecimal roleOut = new BigDecimal(get(role, "cashOut"));
                List<String> roleTx = new ArrayList<>();
                for (Object id : Json.list(role.get("transactionIds"))) roleTx.add(Json.text(id));
                boolean female = gender.equals("F") || gender.equals("FEMALE");
                boolean male = gender.equals("M") || gender.equals("MALE");

                person.add("fc2:ActivityPartyTypeCode", ROLE_TO_PARTY_TYPE.get(get(role, "role")), null);
                if (!entity && birth.isEmpty()) person.add("fc2:BirthDateUnknownIndicator", "Y", null);
                if (!entity && female) person.add("fc2:FemaleGenderIndicator", "Y", null);
                if (!entity && !birth.isEmpty()) person.add("fc2:IndividualBirthDateText", yyyymmdd(birth), null);
                if (recordIn && roleIn.signum() > 0) person.add("fc2:IndividualEntityCashInAmountText", wholeDollars(roleIn), null);
                if (recordOut && roleOut.signum() > 0) person.add("fc2:IndividualEntityCashOutAmountText", wholeDollars(roleOut), null);
                if (!entity && male) person.add("fc2:MaleGenderIndicator", "Y", null);
                if (roleTx.size() > 1) person.add("fc2:MultipleTransactionsPersonsIndividualsIndicator", "Y", null);
                if (entity) person.add("fc2:PartyAsEntityOrganizationIndicator", "Y", null);
                if (!entity && !female && !male) person.add("fc2:UnknownGenderIndicator", "Y", null);
                XmlNode name = person.add("fc2:PartyName", null, next());
                if (lastName.isEmpty()) name.add("fc2:EntityLastNameUnknownIndicator", "Y", null);
                if (!entity && firstName.isEmpty()) name.add("fc2:FirstNameUnknownIndicator", "Y", null);
                name.add("fc2:PartyNameTypeCode", "L", null);
                if (!lastName.isEmpty()) name.add("fc2:RawEntityIndividualLastName", lastName, null);
                if (!entity && !firstName.isEmpty()) name.add("fc2:RawIndividualFirstName", firstName, null);
                if (!entity && !middle.isEmpty()) name.add("fc2:RawIndividualMiddleName", cut(middle, 35), null);
                if (!entity && !suffix.isEmpty()) name.add("fc2:RawIndividualNameSuffixText", cut(suffix, 35), null);
                address(person, rec);
                String ph = filingPhone(get(rec, "phone_number"));
                if (!ph.isEmpty()) phone(person, ph, cut(filingPhone(get(rec, "phone_extension")), 6));
                String tin = get(rec, "tin").strip();
                String tinCode = TIN_TYPE.getOrDefault(get(rec, "tin_type").toUpperCase(), entity ? "2" : "1");
                if (!tin.isEmpty()) identification(person, filingTin(tin, partyId), tinCode);
                else identification(person, "", "", true, "", "", "");
                if (!entity) {
                    String idNumber = cut(alnum(get(rec, "identification_number")), 25);
                    if (!idNumber.isEmpty()) {
                        String[] idCode = idTypeCode(get(rec, "identification_type"));
                        identification(person, idNumber, idCode[0], false, rec.containsKey("country") ? get(rec, "country") : "US",
                            get(rec, "identification_issuing_state"), idCode[1]);
                    } else {
                        person.add("fc2:PartyIdentification", null, next()).add("fc2:IdentificationPresentUnknownIndicator", "Y", null);
                    }
                }
                if (!get(rec, "occupation").isEmpty()) {
                    XmlNode occupation = person.add("fc2:PartyOccupationBusiness", null, next());
                    String naics = get(rec, "industry_code").strip();
                    if (Pattern.matches("\\d{6}", naics)) occupation.add("fc2:NAICSCode", naics, null);
                    occupation.add("fc2:OccupationBusinessText", cut(get(rec, "occupation"), 50), null);
                }
                String email = get(rec, "email_address").strip();
                if (!email.isEmpty() && email.contains("@")) person.add("fc2:ElectronicAddress", null, next()).add("fc2:ElectronicAddressText", cut(email, 517), null);
                Set<String> seen = new HashSet<>();
                List<String> sorted = new ArrayList<>(roleTx);
                sorted.sort(Comparator.naturalOrder());
                for (String txId : sorted) {
                    Map<String, Object> tx = transactions.get(txId);
                    Map<String, Object> account = accounts.getOrDefault(get(tx, "account_id"), Map.of());
                    String acctNo = alnum(or(account, "account_number", "deposit_account_number").isEmpty() ? get(tx, "account_id") : or(account, "account_number", "deposit_account_number"));
                    acctNo = cut(acctNo, 40);
                    String assocCode = "cash-in".equals(get(tx, "direction")) ? "8" : "9";
                    if (!seen.add(acctNo + "|" + assocCode)) continue;
                    XmlNode acct = person.add("fc2:Account", null, next());
                    acct.add("fc2:AccountNumberText", cut(acctNo, 40), null);
                    acct.add("fc2:PartyAccountAssociation", null, next()).add("fc2:PartyAccountAssociationTypeCode", assocCode, null);
                }
            }

            XmlNode detailRoot = activity.add("fc2:CurrencyTransactionActivity", null, next());
            Set<String> used = new HashSet<>();
            for (Map<String, Object> tx : caseTx) used.add(CHANNEL_INDICATORS.get(normaliseChannel(get(tx, "channel"))));
            for (String indicator : List.of("AggregateTransactionIndicator", "ArmoredCarServiceIndicator", "ATMIndicator",
                    "MailDepositShipmentIndicator", "NightDepositIndicator", "SharedBranchingIndicator"))
                detailRoot.add("fc2:" + indicator, used.contains(indicator) ? "Y" : null, null);
            detailRoot.add("fc2:TotalCashInReceiveAmountText", recordIn ? wholeDollars(cashInTotal) : null, null);
            detailRoot.add("fc2:TotalCashOutAmountText", recordOut ? wholeDollars(cashOutTotal) : null, null);
            detailRoot.add("fc2:TransactionDateText", yyyymmdd(get(decision, "businessDate")), null);

            TreeMap<String[], BigDecimal> totals = new TreeMap<>((a, b) -> a[0].equals(b[0]) ? a[1].compareTo(b[1]) : a[0].compareTo(b[0]));
            for (Map<String, Object> tx : caseTx) {
                String[] key = txTypeCode(tx);
                boolean in = "cash-in".equals(get(tx, "direction"));
                if (in && !recordIn) continue;
                if ("cash-out".equals(get(tx, "direction")) && !recordOut) continue;
                totals.merge(key, new BigDecimal(get(tx, "currency_amount")), BigDecimal::add);
            }
            if (totals.isEmpty()) totals.put(txTypeCode(caseTx.get(0)), new BigDecimal(get(caseTx.get(0), "currency_amount")));
            for (Map.Entry<String[], BigDecimal> e : totals.entrySet()) {
                XmlNode d = detailRoot.add("fc2:CurrencyTransactionActivityDetail", null, next());
                String amountText = wholeDollars(e.getValue());
                d.add("fc2:CurrencyTransactionActivityDetailTypeCode", e.getKey()[0], null);
                d.add("fc2:DetailTransactionAmountText", amountText, null);
                d.add("fc2:OtherCurrencyTransactionActivityDetailText", e.getKey()[1], null);
                d.add("fc2:OtherForeignCurrencyCountryText", null, null);
                totalDetailAmount += amountText.isEmpty() ? 0 : Long.parseLong(amountText);
            }
            activityMap.add("{\"activitySeqNum\":" + activitySeq + ",\"caseId\":" + (decision.get("caseId") == null ? "null" : CtrxValidator.quote(get(decision, "caseId")))
                + ",\"businessDate\":" + CtrxValidator.quote(get(decision, "businessDate"))
                + ",\"applicablePartyId\":" + CtrxValidator.quote(get(decision, "applicablePartyId"))
                + ",\"ruleSetVersion\":" + CtrxValidator.quote(get(decision, "ruleSetVersion")) + "}");
        }

        root.attrs.put("ActivityCount", String.valueOf(reportable.size()));
        root.attrs.put("PartyCount", String.valueOf(partyCount));
        root.attrs.put("TotalAmount", String.valueOf(totalDetailAmount));
        StringBuilder xml = new StringBuilder("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
        root.write(xml, 0);
        String metadata = "{\"activityMap\":[" + String.join(",", activityMap) + "],\"activityCount\":" + reportable.size()
            + ",\"partyCount\":" + partyCount + ",\"totalAmount\":" + totalDetailAmount + ",\"formTypeCode\":\"CTRX\",\"transmitterControlCode\":"
            + CtrxValidator.quote(get(filer, "transmitterControlCode")) + "}";
        return new Output(xml.toString(), metadata);
    }

    private static Map<String, Map<String, Object>> index(Object rows, String key) {
        Map<String, Map<String, Object>> m = new HashMap<>();
        for (Object r : Json.list(rows)) m.put(get(Json.obj(r), key), Json.obj(r));
        return m;
    }

    /** CLI: java -cp out ctr.xml.CtrxBuilder request.json output.xml  -> writes the XML, prints the metadata JSON. */
    public static void main(String[] args) throws Exception {
        if (args.length != 2) { System.err.println("usage: CtrxBuilder REQUEST.json OUTPUT.xml"); System.exit(2); }
        Output out = new CtrxBuilder().build(Json.obj(Json.parse(Files.readString(Path.of(args[0])))));
        Files.writeString(Path.of(args[1]), out.xml(), StandardCharsets.UTF_8);
        System.out.println(out.metadataJson());
    }
}

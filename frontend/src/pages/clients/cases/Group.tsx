import { useMutation, useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { apiDelete, apiGet, apiPost } from "../../../api";
import { useMe } from "../../../auth";
import { useConfirm } from "../../../components/ConfirmDialog";
import { Field, useFieldErrors } from "../../../components/Field";
import type { ContactListItem, GroupMember, VisaCase } from "../../../contacts";
import { ContactSearch } from "../ContactSearch";
import { cardPath, showCase } from "../cardTabs";
import { ErrorAlert, Row, useRefreshCards } from "./common";

// The case's submission group: who is in it, and joining or leaving it.
// Part of the cases of the client's card (pages/clients/Cases.tsx, backlog 3.14.2).

/** The submission group. Only the specialist puts cases in a group or takes them out: a
 * case given to an employee opens its whole group to them, so an employee only sees it. */
export function Group({ visaCase: c }: { visaCase: VisaCase }) {
  const me = useMe();
  if (me.data?.role === "specialist") return <GroupEditor visaCase={c} />;
  if (c.group.length === 0) return null;
  return (
    <div className="case-group">
      <GroupMembers visaCase={c} />
    </div>
  );
}

function GroupMembers({ visaCase: c }: { visaCase: VisaCase }) {
  const { t } = useTranslation();
  return (
    <Row label={t("cases.group")}>
      {c.group.length > 0 &&
        c.group.map((m, i) => (
          <span key={m.case_id}>
            {i > 0 && ", "}
            <Link to={cardPath(m.contact_id, "cases")} state={showCase(m.case_id)}>
              {m.full_name}
            </Link>
            <span className="muted"> {t("cases.number", { number: m.number })}</span>
          </span>
        ))}
    </Row>
  );
}

/** «Добавить в группу»: the specialist finds the family member by name, then picks one of
 * their cases. Clients are not linked to each other (backlog 1.15.11), so nobody is
 * offered before the search. */
function GroupEditor({ visaCase: c }: { visaCase: VisaCase }) {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const refresh = useRefreshCards();
  const [adding, setAdding] = useState(false);
  const [member, setMember] = useState<ContactListItem | null>(null);
  const [picked, setPicked] = useState("");
  const candidates = useQuery({
    queryKey: ["cases", c.id, "group-candidates", member?.id],
    queryFn: () =>
      apiGet<GroupMember[]>(`/cases/${c.id}/group-candidates?contact_id=${member?.id}`),
    enabled: member !== null,
  });
  // A client with one case that can join: it is the one.
  const only = candidates.data?.length === 1 ? candidates.data[0].case_id : "";
  const chosen = picked || only;
  const close = () => {
    setAdding(false);
    setMember(null);
    setPicked("");
  };
  const join = useMutation({
    mutationFn: () => apiPost<VisaCase>(`/cases/${c.id}/group`, { case_id: chosen }),
    onSuccess: () => {
      close();
      void refresh();
    },
  });
  const leave = useMutation({
    mutationFn: () => apiDelete<void>(`/cases/${c.id}/group`),
    onSuccess: () => void refresh(),
  });
  const joinErrors = useFieldErrors(join.error, {
    codes: { in_another_group: "case_id", self_link: "case_id" },
  });

  return (
    <div className="case-group">
      <GroupMembers visaCase={c} />
      {adding ? (
        <form
          ref={joinErrors.form}
          className="form-card"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            join.mutate();
          }}
        >
          {member === null ? (
            <ContactSearch
              exclude={new Set([c.contact_id, ...c.group.map((m) => m.contact_id)])}
              onPick={(found) => {
                setMember(found);
                setPicked("");
              }}
            />
          ) : (
            <>
              <p>
                <strong>{member.full_name}</strong>{" "}
                <button
                  type="button"
                  className="link-button"
                  onClick={() => {
                    setMember(null);
                    setPicked("");
                  }}
                >
                  {t("contacts.pickAnother")}
                </button>
              </p>
              {candidates.data && candidates.data.length === 0 ? (
                <p className="muted small">{t("cases.noCandidates")}</p>
              ) : (
                <Field label={t("cases.joinWith")} error={joinErrors.at("case_id")}>
                  {(control) => (
                    <select
                      {...control}
                      required
                      value={chosen}
                      onChange={(e) => setPicked(e.target.value)}
                    >
                      <option value="" />
                      {(candidates.data ?? []).map((m) => (
                        <option key={m.case_id} value={m.case_id}>
                          {m.full_name} · {t("cases.number", { number: m.number })} ·{" "}
                          {t(`cases.stage.${m.stage}`)}
                        </option>
                      ))}
                    </select>
                  )}
                </Field>
              )}
            </>
          )}
          {candidates.isError && <ErrorAlert error={candidates.error} />}
          {joinErrors.general ? <ErrorAlert error={joinErrors.general} /> : null}
          <div className="form-actions">
            <button type="submit" className="btn btn-sm btn-p" disabled={!chosen || join.isPending}>
              {t("cases.join")}
            </button>
            <button type="button" className="btn btn-sm" onClick={close}>
              {t("common.cancel")}
            </button>
          </div>
        </form>
      ) : (
        <div className="note-actions">
          <button type="button" className="link-button" onClick={() => setAdding(true)}>
            {t("cases.addToGroup")}
          </button>
          {c.group_id && (
            <button
              type="button"
              className="link-button"
              disabled={leave.isPending}
              onClick={async () => {
                if (await confirm({ message: t("cases.confirmLeave"), action: t("confirm.remove") })) {
                  leave.mutate();
                }
              }}
            >
              {t("cases.leaveGroup")}
            </button>
          )}
        </div>
      )}
      {leave.isError && <ErrorAlert error={leave.error} />}
    </div>
  );
}

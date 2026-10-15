import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  CheckCircle2,
  ExternalLink,
  Filter,
  Loader2,
  RefreshCw,
  Search,
  Send,
  Table2,
  Users,
  XCircle,
} from 'lucide-react'

const API_URL = normalizeApiUrl(import.meta.env.VITE_API_URL || '')
const RECENT_SEARCHES_KEY = 'leadsphere.linkedin.recentSearches.v1'

const emptySearchForm = {
  icp_description: '',
  industry: '',
  location: '',
  job_title: '',
  keywords: '',
  company_name: '',
  service_provided: '',
  company_website_url: '',
  company_description: '',
  max_results: 25,
}

function App() {
  const [form, setForm] = useState(emptySearchForm)
  const [leads, setLeads] = useState([])
  const [recentSearches, setRecentSearches] = useState(() => loadRecentSearches())
  const [apiState, setApiState] = useState('checking')
  const [apiHealth, setApiHealth] = useState(null)
  const [loadingPhase, setLoadingPhase] = useState('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [sortBy, setSortBy] = useState('name')
  const [searchMode, setSearchMode] = useState('manual')
  const [activeSearchId, setActiveSearchId] = useState(null)
  const [activeSearchCsvPath, setActiveSearchCsvPath] = useState('')
  const [conversationLead, setConversationLead] = useState(null)
  const [conversationReply, setConversationReply] = useState('')
  const [conversationHistory, setConversationHistory] = useState([])
  const [conversationResponse, setConversationResponse] = useState(null)
  const [conversationLoading, setConversationLoading] = useState(false)
  const [hasSearched, setHasSearched] = useState(false)

  const loading = Boolean(loadingPhase)
  const sortedLeads = useMemo(() => sortLeads(leads, sortBy), [leads, sortBy])
  const averageScore = leads.length ? Math.round(leads.reduce((sum, lead) => sum + Number(lead.ai_score || 0), 0) / leads.length) : 0
  const visibleConversationThread = useMemo(
    () => conversationThreadForLead(conversationLead, conversationHistory),
    [conversationLead, conversationHistory],
  )
  const modalLatestResponse = useMemo(
    () => latestGeneratedResponse(conversationLead, conversationHistory),
    [conversationLead, conversationHistory],
  )

  const api = useCallback(async (path, options = {}) => {
    let response
    try {
      response = await fetch(`${API_URL}${path}`, {
        ...options,
        headers: options.body ? { 'Content-Type': 'application/json', ...(options.headers || {}) } : options.headers,
        body: options.body ? JSON.stringify(options.body) : undefined,
      })
    } catch (err) {
      throw new Error(connectionErrorMessage(err, API_URL))
    }

    setApiState('online')

    if (!response.ok) {
      let detail = response.status >= 500 ? 'Internal server error' : `Request failed with status ${response.status}`
      try {
        const payload = await response.json()
        detail = payload.detail || detail
      } catch {
        // Keep generic detail.
      }
      throw new Error(Array.isArray(detail) ? detail.map((item) => item.msg).join(', ') : detail)
    }

    if (response.status === 204) return null
    return response.json()
  }, [])

  const checkApi = useCallback(async () => {
    setApiState('checking')
    try {
      const health = await api('/api/health')
      setApiHealth(health)
      setApiState('online')
      if (Array.isArray(health.configurationErrors) && health.configurationErrors.length > 0) {
        setError(health.configurationErrors.join(', '))
      } else {
        setError('')
      }
    } catch (err) {
      setApiHealth(null)
      setApiState('offline')
      setError(err.message)
    }
  }, [api])

  useEffect(() => {
    checkApi()
  }, [checkApi])

  async function runDiscovery(event) {
    event?.preventDefault()
    setError('')
    setMessage('')
    setLeads([])
    setHasSearched(true)
    setLoadingPhase('Searching for leads...')

    const scoringTimer = window.setTimeout(() => {
      setLoadingPhase('Scoring leads with local rules...')
    }, 1200)

    try {
      const timestamp = new Date().toISOString()
      const parsedCriteria = searchMode === 'icp' ? parseIcpDescription(form.icp_description) : manualSearchCriteria(form)
      const criteria = {
        ...parsedCriteria,
        max_results: Number(form.max_results) || 25,
      }
      const payload = criteria
      const response = await api('/api/linkedin-discovery', {
        method: 'POST',
        body: payload,
      })
      const scoredLeads = addGeneratedMessageFields(response.leads || [], form)
      setLeads(scoredLeads)

      const csvResponse = await api('/api/csv/search', {
        method: 'POST',
        body: {
          timestamp,
          leads: scoredLeads,
        },
      })
      const searchRecord = {
        id: createSearchId(timestamp),
        timestamp,
        search_type: searchMode,
        search_input: searchMode === 'icp' ? form.icp_description : recentSearchLabel(criteria),
        criteria,
        csv_file_path: csvResponse.csv_path,
        csv_filename: csvResponse.filename,
        lead_count: scoredLeads.length,
        leads: scoredLeads,
      }
      storeRecentSearch(searchRecord)
      setActiveSearchId(searchRecord.id)
      setActiveSearchCsvPath(searchRecord.csv_file_path)

      if (scoredLeads.length === 0) {
        setMessage(`No scored LinkedIn leads found. CSV created: ${csvResponse.filename}.`)
      } else {
        setMessage(`${scoredLeads.length} scored LinkedIn lead${scoredLeads.length === 1 ? '' : 's'} found. CSV created: ${csvResponse.filename}.`)
      }
    } catch (err) {
      setError(err.message)
    } finally {
      window.clearTimeout(scoringTimer)
      setLoadingPhase('')
    }
  }

  async function syncToCsv() {
    if (leads.length === 0) {
      setError('No scored LinkedIn leads found for the provided search criteria.')
      return
    }

    setError('')
    setMessage('')
    setLoadingPhase('Exporting to CSV...')

    try {
      const response = await api('/api/csv/sync', {
        method: 'POST',
        body: { leads },
      })
      setMessage(response?.message || 'Leads exported to CSV.')
    } catch (err) {
      setError(err.message)
    } finally {
      setLoadingPhase('')
    }
  }

  async function handleMessageClick(lead) {
    setError('')
    setMessage('')

    if (hasLeadFollowUp(lead)) {
      await handleRespondClick(lead)
      return
    }

    if (!lead.linkedin_profile_url) {
      setError('LinkedIn URL missing for this lead.')
      return
    }

    const companyName = valueOrNull(form.company_name)
    const serviceProvided = valueOrNull(form.service_provided)
    if (!companyName || !serviceProvided) {
      setError('Company Name and Service Provided are required before creating a message.')
      return
    }

    const outboundMessage = buildLinkedInMessage(lead, companyName, serviceProvided)
    const messageCreatedAt = new Date().toISOString()

    try {
      await navigator.clipboard.writeText(outboundMessage)
    } catch (err) {
      setError(`Failed to copy message: ${err.message || 'clipboard unavailable'}`)
      return
    }

    window.open(lead.linkedin_profile_url, '_blank')
    const identity = conversationIdentity(lead)
    let savedHistory = []
    try {
      const savedOutbound = await api('/api/conversations/outbound', {
        method: 'POST',
        body: {
          lead_id: leadId(lead),
          linkedin_url: lead.linkedin_profile_url,
          lead_name: valueOrNull(lead.name),
          lead_company: valueOrNull(lead.company),
          outbound_message: outboundMessage,
          search_csv_path: activeSearchCsvPath || null,
        },
      })
      savedHistory = savedOutbound.history || []
    } catch (err) {
      setError(err.message)
      return
    }

    updateLeadEverywhere(identity, (currentLead) => ({
      ...currentLead,
      generated_message: outboundMessage,
      outbound_message: outboundMessage,
      message_created_at: messageCreatedAt,
      last_conversation_at: messageCreatedAt,
      conversation_count: savedHistory.length || Number(currentLead.conversation_count || 0) + 1,
      conversation_history: savedHistory.length ? savedHistory : appendLocalConversationEvent(currentLead.conversation_history, {
        type: 'outbound',
        message: outboundMessage,
        timestamp: messageCreatedAt,
        lead_id: leadId(currentLead),
        linkedin_url: currentLead.linkedin_profile_url || '',
        lead_name: currentLead.name || '',
        lead_company: currentLead.company || '',
      }),
    }))
    setConversationLead((currentLead) =>
      leadMatchesIdentity(currentLead, identity)
        ? {
            ...currentLead,
            generated_message: outboundMessage,
            outbound_message: outboundMessage,
            message_created_at: messageCreatedAt,
            last_conversation_at: messageCreatedAt,
            conversation_count: savedHistory.length || Number(currentLead.conversation_count || 0) + 1,
            conversation_history: savedHistory.length ? savedHistory : appendLocalConversationEvent(currentLead.conversation_history, {
              type: 'outbound',
              message: outboundMessage,
              timestamp: messageCreatedAt,
              lead_id: leadId(currentLead),
              linkedin_url: currentLead.linkedin_profile_url || '',
              lead_name: currentLead.name || '',
              lead_company: currentLead.company || '',
            }),
          }
        : currentLead,
    )
    setMessage('Message copied. LinkedIn profile opened.')
  }

  async function handleRespondClick(lead) {
    const generatedResponse = latestGeneratedResponse(lead)
    if (!generatedResponse) {
      await openConversation(lead)
      return
    }

    if (!lead.linkedin_profile_url) {
      setError('LinkedIn URL missing for this lead.')
      return
    }

    try {
      await navigator.clipboard.writeText(generatedResponse)
    } catch {
      setError('Could not copy response. Please copy it manually.')
      return
    }

    window.open(lead.linkedin_profile_url, '_blank')
    setMessage('Response copied. LinkedIn profile opened.')
  }

  function storeRecentSearch(searchRecord) {
    const nextRecent = [searchRecord, ...recentSearches].slice(0, 25)
    saveRecentSearches(nextRecent)
  }

  async function clearRecentSearches() {
    const searchCount = recentSearches.length
    if (searchCount === 0) return

    setError('')
    setMessage('')
    try {
      const response = await api('/api/csv/delete-many', {
        method: 'POST',
        body: {
          csv_file_paths: recentSearches.map((search) => search.csv_file_path).filter(Boolean),
        },
      })
      saveRecentSearches([])
      setLeads([])
      setActiveSearchId(null)
      setActiveSearchCsvPath('')
      setHasSearched(false)
      setMessage(`${searchCount} search${searchCount === 1 ? '' : 'es'} and ${response.deleted_count || 0} CSV file${Number(response.deleted_count || 0) === 1 ? '' : 's'} deleted.`)
    } catch (err) {
      setError(err.message)
    }
  }

  async function deleteRecentSearch(search) {
    setError('')
    setMessage('')
    try {
      const response = await api('/api/csv/delete', {
        method: 'POST',
        body: { csv_file_path: search.csv_file_path },
      })
      const nextRecent = recentSearches.filter((item) => item.id !== search.id)
      saveRecentSearches(nextRecent)
      if (search.id === activeSearchId || leadsMatchSearch(leads, search)) {
        setLeads([])
        setActiveSearchId(null)
        setActiveSearchCsvPath('')
        setHasSearched(false)
      }
      setMessage(response.missing ? 'CSV file not found.' : 'Search deleted successfully.')
    } catch (err) {
      if (String(err.message || '').includes('CSV file not found')) {
        const nextRecent = recentSearches.filter((item) => item.id !== search.id)
        saveRecentSearches(nextRecent)
        setMessage('CSV file not found.')
        return
      }
      setError(err.message)
    }
  }

  async function clearAllConversations() {
    setError('')
    setMessage('')
    try {
      const response = await api('/api/conversations', { method: 'DELETE' })
      setConversationHistory([])
      setConversationResponse(null)
      setMessage(response.message || 'All conversations deleted.')
    } catch (err) {
      setError(err.message)
    }
  }

  async function downloadRecentCsv(search) {
    setError('')
    setMessage('')
    if (!search.csv_file_path) {
      removeRecentSearch(search.id)
      setError('CSV file not found.')
      return
    }

    try {
      const response = await fetch(`${API_URL}/api/csv/download?path=${encodeURIComponent(search.csv_file_path)}`)
      if (!response.ok) {
        let detail = response.status === 404 ? 'CSV file not found.' : `Download failed with status ${response.status}`
        try {
          const payload = await response.json()
          detail = payload.detail || detail
        } catch {
          // Keep generic detail.
        }
        if (detail === 'CSV file not found.') {
          removeRecentSearch(search.id)
        }
        throw new Error(detail)
      }

      const blob = await response.blob()
      const url = window.URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = search.csv_filename || 'search_results.csv'
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
      setMessage('CSV download started.')
    } catch (err) {
      setError(err.message)
    }
  }

  function restoreRecentSearch(search) {
    setError('')
    setMessage('')
    setSearchMode(search.search_type === 'icp' ? 'icp' : 'manual')
    setActiveSearchId(search.id)
    setActiveSearchCsvPath(search.csv_file_path || '')
    setForm((current) => ({
      ...current,
      icp_description: search.search_type === 'icp' ? search.search_input || '' : current.icp_description,
      industry: search.criteria?.industry || '',
      location: search.criteria?.location || '',
      job_title: search.criteria?.job_title || '',
      keywords: search.criteria?.keywords || '',
      max_results: search.criteria?.max_results || current.max_results || 25,
    }))
    setLeads(Array.isArray(search.leads) ? search.leads : [])
    setHasSearched(true)
    setMessage(`${search.lead_count || 0} lead${Number(search.lead_count || 0) === 1 ? '' : 's'} loaded from recent search.`)
  }

  async function openConversation(lead) {
    setError('')
    setMessage('')
    setConversationLead(lead)
    setConversationReply('')
    setConversationResponse(null)
    setConversationHistory([])

    const query = conversationQuery(lead)
    if (!query) {
      setError('Lead identifier missing for this lead.')
      return
    }

    try {
      const response = await api(`/api/conversations?${query}`)
      const history = response.conversations || []
      setConversationHistory(history)
      setConversationResponse(latestGeneratedResponse(history.length ? { ...lead, conversation_history: history } : lead, history)
        ? {
            generated_response: latestGeneratedResponse({ ...lead, conversation_history: history }, history),
            latest_generated_response: latestGeneratedResponse({ ...lead, conversation_history: history }, history),
            customer_reply: latestCustomerReply({ ...lead, conversation_history: history }, history),
            latest_customer_reply: latestCustomerReply({ ...lead, conversation_history: history }, history),
          }
        : null)
      updateLeadEverywhere(conversationIdentity(lead), (currentLead) => ({
        ...currentLead,
        conversation_history: history,
        conversation_count: history.length,
        latest_customer_reply: latestCustomerReply(currentLead, history) || currentLead.latest_customer_reply,
        latest_generated_response: latestGeneratedResponse(currentLead, history) || currentLead.latest_generated_response,
        customer_reply: latestCustomerReply(currentLead, history) || currentLead.customer_reply,
        generated_response: latestGeneratedResponse(currentLead, history) || currentLead.generated_response,
        last_conversation_at: latestConversationTimestamp(history) || currentLead.last_conversation_at,
      }))
    } catch (err) {
      setError(err.message)
    }
  }

  async function saveConversationReply() {
    if (!conversationLead) return
    setError('')
    setMessage('')

    const identity = conversationIdentity(conversationLead)
    if (!identity) {
      setError('Lead identifier missing for this lead.')
      return
    }

    const companyName = valueOrNull(form.company_name)
    const serviceProvided = valueOrNull(form.service_provided)
    if (!companyName || !serviceProvided) {
      setError('Company Name and Service Provided are required before generating a response.')
      return
    }

    const customerReply = valueOrNull(conversationReply)
    if (!customerReply) {
      setError('Paste a LinkedIn reply before saving.')
      return
    }

    setConversationLoading(true)
    try {
      const response = await api('/api/conversations/reply', {
        method: 'POST',
        body: {
          lead_id: leadId(conversationLead),
          linkedin_url: conversationLead.linkedin_profile_url || null,
          lead_name: valueOrNull(conversationLead.name),
          lead_company: valueOrNull(conversationLead.company),
          job_title: valueOrNull(conversationLead.job_title),
          company_name: companyName,
          service_provided: serviceProvided,
          company_website_url: valueOrNull(form.company_website_url),
          company_description: valueOrNull(form.company_description),
          outbound_message: outboundMessageForLead(conversationLead),
          customer_reply: customerReply,
          search_csv_path: activeSearchCsvPath || null,
        },
      })
      const history = response.history || response.conversation_history || []
      setConversationHistory(history)
      setConversationResponse(response)
      setConversationReply('')
      updateLeadEverywhere(identity, (currentLead) => ({
        ...currentLead,
        outbound_message: response.outbound_message,
        customer_reply: response.latest_customer_reply || response.customer_reply,
        generated_response: response.latest_generated_response || response.generated_response,
        latest_customer_reply: response.latest_customer_reply || response.customer_reply,
        latest_generated_response: response.latest_generated_response || response.generated_response,
        reply_intent: response.reply_intent,
        next_action: response.next_action,
        last_reply_at: response.last_conversation_at || response.timestamp,
        last_conversation_at: response.last_conversation_at || response.timestamp,
        conversation_count: response.conversation_count || history.length,
        conversation_history: history,
      }))
      setConversationLead((currentLead) =>
        currentLead
          ? {
              ...currentLead,
              outbound_message: response.outbound_message,
              customer_reply: response.latest_customer_reply || response.customer_reply,
              generated_response: response.latest_generated_response || response.generated_response,
              latest_customer_reply: response.latest_customer_reply || response.customer_reply,
              latest_generated_response: response.latest_generated_response || response.generated_response,
              reply_intent: response.reply_intent,
              next_action: response.next_action,
              last_reply_at: response.last_conversation_at || response.timestamp,
              last_conversation_at: response.last_conversation_at || response.timestamp,
              conversation_count: response.conversation_count || history.length,
              conversation_history: history,
            }
          : currentLead,
      )
      try {
        const responseWarnings = [response.ai_warning, response.website_warning].filter(Boolean).join(' ')
        await navigator.clipboard.writeText(response.generated_response)
        setMessage(responseWarnings ? `Response copied to clipboard. ${responseWarnings}` : 'Response copied to clipboard.')
      } catch {
        const responseWarnings = [response.ai_warning, response.website_warning].filter(Boolean).join(' ')
        setError(responseWarnings ? `Could not copy response. Please copy it manually. ${responseWarnings}` : 'Could not copy response. Please copy it manually.')
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setConversationLoading(false)
    }
  }

  async function copyGeneratedResponse() {
    const responseText = conversationResponse?.generated_response || modalLatestResponse
    if (!responseText) {
      setError('No generated response available yet.')
      return
    }
    try {
      await navigator.clipboard.writeText(responseText)
      setMessage('Response copied.')
    } catch (err) {
      setError(`Failed to copy response: ${err.message || 'clipboard unavailable'}`)
    }
  }

  async function copyOriginalOutreach() {
    const outreach = outboundMessageForLead(conversationLead)
    if (!outreach) {
      setError('No original outreach message available yet.')
      return
    }

    try {
      await navigator.clipboard.writeText(outreach)
      setMessage('Original outreach copied.')
    } catch {
      setError('Could not copy original outreach. Please copy it manually.')
    }
  }

  function openConversationLinkedIn() {
    if (!conversationLead?.linkedin_profile_url) {
      setError('LinkedIn URL missing for this lead.')
      return
    }
    window.open(conversationLead.linkedin_profile_url, '_blank')
  }

  function updateLeadEverywhere(identity, updater) {
    setLeads((currentLeads) =>
      currentLeads.map((lead) => (leadMatchesIdentity(lead, identity) ? updater(lead) : lead)),
    )
    setRecentSearches((currentSearches) => {
      const nextSearches = currentSearches.map((search) => {
        if (search.id !== activeSearchId || !Array.isArray(search.leads)) return search
        return {
          ...search,
          leads: search.leads.map((lead) => (leadMatchesIdentity(lead, identity) ? updater(lead) : lead)),
        }
      })
      window.localStorage.setItem(RECENT_SEARCHES_KEY, JSON.stringify(nextSearches))
      return nextSearches
    })
  }

  function removeRecentSearch(searchId) {
    saveRecentSearches(recentSearches.filter((search) => search.id !== searchId))
  }

  function saveRecentSearches(nextRecent) {
    setRecentSearches(nextRecent)
    if (nextRecent.length === 0) {
      window.localStorage.removeItem(RECENT_SEARCHES_KEY)
    } else {
      window.localStorage.setItem(RECENT_SEARCHES_KEY, JSON.stringify(nextRecent))
    }
  }

  return (
    <div className="min-h-screen bg-[#f8fafc] text-slate-800">
      <header className="sticky top-0 z-40 border-b border-slate-200 bg-white">
        <div className="flex min-h-16 flex-col gap-3 px-6 py-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-slate-900 text-white shadow-sm">
              <Users className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-xl font-bold text-slate-900 tracking-tight">LinkedIn Lead Discovery</h1>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button className="command-button" disabled={loading} onClick={checkApi} type="button">
              <RefreshCw className={`h-4 w-4 ${apiState === 'checking' ? 'animate-spin' : ''}`} />
              Refresh
            </button>
            <button className="command-button" disabled={loading || leads.length === 0} onClick={syncToCsv} type="button">
              <Send className="h-4 w-4" />
              Export To CSV
            </button>
            <button className="primary-button" disabled={loading} onClick={runDiscovery} type="button">
              {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
              LinkedIn Discovery
            </button>
          </div>
        </div>
      </header>

      <div className="grid min-h-[calc(100vh-64px)] grid-cols-1 lg:grid-cols-[290px_minmax(0,1fr)_350px]">
        <aside className="border-b border-slate-200 bg-slate-50/50 lg:border-b-0 lg:border-r">
          <div className="border-b border-slate-200 p-4">
            <h2 className="mb-3 text-xs font-bold uppercase tracking-wider text-slate-400">Discovery Summary</h2>
            <div className="space-y-3">
              <SummaryCard label="Scored Leads" value={leads.length} icon={Users} />
              <SummaryCard label="Average Score" value={averageScore || '-'} icon={Table2} />
            </div>
          </div>

          <div className="p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h2 className="text-xs font-bold uppercase tracking-wider text-slate-400">Recent Searches</h2>
              <div className="flex gap-2">
                <button className="text-[11px] font-semibold text-[#0284c7] hover:text-[#0369a1] transition-colors" onClick={clearAllConversations} type="button">
                  Clear Chat
                </button>
                {recentSearches.length > 0 && (
                  <button className="text-[11px] font-semibold text-[#0284c7] hover:text-[#0369a1] transition-colors" onClick={clearRecentSearches} type="button">
                    Clear All
                  </button>
                )}
              </div>
            </div>
            <div className="space-y-3 max-h-[calc(100vh-320px)] overflow-y-auto pr-1">
              {recentSearches.length === 0 && (
                <div className="rounded-xl border border-dashed border-slate-200 bg-white p-4 text-center text-xs text-slate-400 shadow-sm">
                  No recent searches
                </div>
              )}
              {recentSearches.map((search) => (
                <div className="rounded-xl border border-slate-200 bg-white p-3 shadow-sm hover:border-slate-300 transition-colors" key={search.id}>
                  <button className="w-full text-left" onClick={() => restoreRecentSearch(search)} type="button">
                    <div className="truncate text-xs font-semibold text-slate-700">{search.search_input || recentSearchLabel(search.criteria || search)}</div>
                    <div className="mt-1 truncate text-[10px] text-slate-400">{recentSearchMeta(search)}</div>
                  </button>
                  <div className="mt-2.5 flex items-center justify-between gap-2 text-[10px] text-slate-500 border-t border-slate-55 pt-2">
                    <span className="truncate text-slate-400 font-mono">{search.csv_filename || 'CSV pending'}</span>
                    <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-slate-600 font-semibold">
                      {Number(search.lead_count || 0)} lead{Number(search.lead_count || 0) === 1 ? '' : 's'}
                    </span>
                  </div>
                  <div className="mt-3 grid grid-cols-2 gap-2">
                    <button className="inline-flex h-7 items-center justify-center gap-1 rounded-md border border-slate-200 bg-white px-2 text-xs font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900 transition-colors shadow-sm" onClick={() => downloadRecentCsv(search)} type="button">
                      CSV
                    </button>
                    <button className="inline-flex h-7 items-center justify-center gap-1 rounded-md border border-rose-100 bg-rose-50/50 px-2 text-xs font-medium text-rose-600 hover:bg-rose-50 hover:text-rose-700 transition-colors" onClick={() => deleteRecentSearch(search)} type="button">
                      Delete
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </aside>

        <main className="min-w-0 bg-[#f8fafc] p-6 space-y-6">
          <div className="rounded-xl border border-slate-200 bg-white px-6 py-4 shadow-sm flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
            <div>
              <h2 className="text-base font-bold text-slate-900">Scored LinkedIn Leads</h2>
              <p className="text-xs text-slate-500 mt-0.5">Scored leads evaluated by rule-based analysis and ready for outreach.</p>
            </div>
            <div className="grid grid-cols-2 gap-4 text-sm shrink-0">
              <Metric label="Total Leads" value={leads.length} />
              <Metric label="Avg Score" value={averageScore || '-'} />
            </div>
          </div>

          {(error || message || loadingPhase) && (
            <div className={`flex items-start gap-2.5 rounded-xl border p-4 text-xs font-medium shadow-sm transition-all duration-200 ${error ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-emerald-200 bg-emerald-50 text-emerald-700'}`}>
              {error ? <XCircle className="mt-0.5 h-4.5 w-4.5 shrink-0" /> : loadingPhase ? <Loader2 className="mt-0.5 h-4.5 w-4.5 shrink-0 animate-spin" /> : <CheckCircle2 className="mt-0.5 h-4.5 w-4.5 shrink-0" />}
              <span className="leading-relaxed">{error || loadingPhase || message}</span>
            </div>
          )}

          <section className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
            <div className="flex flex-col gap-3 border-b border-slate-200 px-6 py-4 lg:flex-row lg:items-center lg:justify-between bg-slate-50/50">
              <div className="flex min-w-0 items-center gap-2">
                <Table2 className="h-4 w-4 text-slate-500" />
                <h2 className="text-sm font-semibold text-slate-800">Lead CRM View</h2>
              </div>
              <div className="flex h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 shadow-sm">
                <Filter className="h-4 w-4 text-slate-400" />
                <select
                  className="bg-transparent text-xs font-semibold text-slate-600 outline-none cursor-pointer"
                  value={sortBy}
                  onChange={(event) => setSortBy(event.target.value)}
                >
                  <option value="name">Sort by Name</option>
                  <option value="score">Sort by Score</option>
                </select>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="min-w-[1250px] w-full text-slate-700">
                <thead className="bg-slate-50 text-left text-[11px] font-bold uppercase tracking-wider text-slate-400 border-b border-slate-200">
                  <tr>
                    <th className="px-6 py-3.5">Name</th>
                    <th className="px-6 py-3.5">Job Title</th>
                    <th className="px-6 py-3.5">Company</th>
                    <th className="px-6 py-3.5">Location</th>
                    <th className="px-6 py-3.5">LinkedIn Profile</th>
                    <th className="px-6 py-3.5">Website</th>
                    <th className="px-6 py-3.5">Email</th>
                    <th className="px-6 py-3.5">Lead Score</th>
                    <th className="px-6 py-3.5">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {sortedLeads.length === 0 && (
                    <tr>
                      <td className="px-6 py-16 text-center text-xs text-slate-400" colSpan="9">
                        {emptyTableMessage({ loading, loadingPhase, error, hasSearched })}
                      </td>
                    </tr>
                  )}
                  {sortedLeads.map((lead, index) => (
                    <tr key={conversationIdentity(lead) || `lead-${index}`} className="align-middle hover:bg-slate-50/50 transition-colors duration-150">
                      <td className="px-6 py-4 font-semibold text-slate-800 text-xs">{lead.name}</td>
                      <td className="max-w-[220px] px-6 py-4 truncate text-xs">{lead.job_title}</td>
                      <td className="max-w-[220px] px-6 py-4 truncate text-xs">{lead.company}</td>
                      <td className="px-6 py-4 text-xs">{lead.location || '-'}</td>
                      <td className="max-w-[220px] px-6 py-4">
                        <ExternalLinkCell href={lead.linkedin_profile_url} label="Open profile" />
                      </td>
                      <td className="max-w-[220px] px-6 py-4">
                        <ExternalLinkCell href={lead.website} label={lead.website || '-'} />
                      </td>
                      <td className="px-6 py-4 text-xs font-mono">{lead.email || '-'}</td>
                      <td className="px-6 py-4">
                        <ScoreBadge score={lead.ai_score} />
                      </td>
                      <td className="px-6 py-4">
                        <div className="flex flex-wrap gap-2">
                          <button className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-medium text-slate-700 hover:bg-slate-50 hover:text-slate-900 transition-colors shadow-sm" onClick={() => handleMessageClick(lead)} type="button">
                            {hasLeadFollowUp(lead) ? 'Respond' : 'Message'}
                          </button>
                          <button className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-medium text-slate-700 hover:bg-slate-50 hover:text-slate-900 transition-colors shadow-sm" onClick={() => openConversation(lead)} type="button">
                            Chat
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </main>

        <aside className="border-t border-slate-200 bg-[#f8fafc] lg:border-l lg:border-t-0 flex flex-col">
          <form className="flex h-full flex-col" onSubmit={runDiscovery}>
            <div className="flex-1 overflow-y-auto p-5 space-y-6">
              
              {/* Lead Search Section */}
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm space-y-4">
                <div className="flex items-center gap-3 border-b border-slate-100 pb-3">
                  <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-sky-50 text-[#0284c7]">
                    <Search className="h-4 w-4" />
                  </span>
                  <div>
                    <h3 className="text-sm font-semibold text-slate-800">Lead Search</h3>
                    <p className="text-[11px] text-slate-500">Configure target audience filters</p>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <label className={`flex h-9 items-center justify-center rounded-lg border text-center text-xs font-medium cursor-pointer transition ${searchMode === 'icp' ? 'border-[#0284c7] bg-[#f0f7ff] text-[#0284c7] font-semibold shadow-sm' : 'border-slate-200 bg-white text-slate-600 hover:border-slate-300'}`}>
                    <input className="sr-only" checked={searchMode === 'icp'} onChange={() => setSearchMode('icp')} type="radio" />
                    ICP Profile
                  </label>
                  <label className={`flex h-9 items-center justify-center rounded-lg border text-center text-xs font-medium cursor-pointer transition ${searchMode === 'manual' ? 'border-[#0284c7] bg-[#f0f7ff] text-[#0284c7] font-semibold shadow-sm' : 'border-slate-200 bg-white text-slate-600 hover:border-slate-300'}`}>
                    <input className="sr-only" checked={searchMode === 'manual'} onChange={() => setSearchMode('manual')} type="radio" />
                    Manual Filters
                  </label>
                </div>

                <div className="space-y-3">
                  {searchMode === 'icp' ? (
                    <TextAreaField label="Describe Your Ideal Customer" value={form.icp_description} onChange={(value) => setForm((current) => ({ ...current, icp_description: value }))} />
                  ) : (
                    <>
                      <Field label="Industry" value={form.industry} onChange={(value) => setForm((current) => ({ ...current, industry: value }))} />
                      <Field label="Location" value={form.location} onChange={(value) => setForm((current) => ({ ...current, location: value }))} />
                      <Field label="Job Title" value={form.job_title} onChange={(value) => setForm((current) => ({ ...current, job_title: value }))} />
                      <Field label="Keywords" value={form.keywords} onChange={(value) => setForm((current) => ({ ...current, keywords: value }))} />
                    </>
                  )}

                  <label className="field-label">
                    Max Results
                    <input
                      className="field-input mt-1.5"
                      min="1"
                      max="100"
                      type="number"
                      value={form.max_results}
                      onChange={(event) => setForm((current) => ({ ...current, max_results: event.target.value }))}
                    />
                  </label>
                </div>
              </div>

              {/* Your Company Context Section */}
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm space-y-4">
                <div className="flex items-center gap-3 border-b border-slate-100 pb-3">
                  <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600">
                    <Users className="h-4 w-4" />
                  </span>
                  <div>
                    <h3 className="text-sm font-semibold text-slate-800">Company Context</h3>
                    <p className="text-[11px] text-slate-500">Outreach message customization</p>
                  </div>
                </div>

                <div className="space-y-3">
                  <Field label="Company Name" value={form.company_name} onChange={(value) => setForm((current) => ({ ...current, company_name: value }))} />
                  <Field label="Service Provided" value={form.service_provided} onChange={(value) => setForm((current) => ({ ...current, service_provided: value }))} />
                  <Field label="Company Website URL" value={form.company_website_url} onChange={(value) => setForm((current) => ({ ...current, company_website_url: value }))} />
                  <TextAreaField
                    label="Company Description"
                    value={form.company_description}
                    onChange={(value) => setForm((current) => ({ ...current, company_description: value }))}
                    placeholder="Describe what your company does, who you help, and what value you provide."
                  />
                </div>
              </div>

            </div>
          </form>
        </aside>
      </div>

      {conversationLead && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-[#1c2430]/50 p-4">
          <div className="max-h-[90vh] w-full max-w-3xl overflow-y-auto rounded-md border border-[#d7dde5] bg-white shadow-xl">
            <div className="flex items-start justify-between gap-4 border-b border-[#d7dde5] px-4 py-3">
              <div>
                <h2 className="text-sm font-semibold">Lead Conversation</h2>
                <p className="mt-1 text-xs text-[#667085]">{conversationLead.name || 'Unknown lead'} / {conversationLead.company || 'Unknown company'}</p>
              </div>
              <button className="command-button h-8 px-2" onClick={() => setConversationLead(null)} type="button">
                Close
              </button>
            </div>

            <div className="space-y-4 p-4">
              <div className="grid gap-3 text-sm md:grid-cols-3">
                <InfoBlock label="Lead Name" value={conversationLead.name || '-'} />
                <InfoBlock label="Lead Company" value={conversationLead.company || '-'} />
                <InfoBlock label="LinkedIn Profile" value={conversationLead.linkedin_profile_url || '-'} />
              </div>

              <div>
                <div className="mb-1 text-sm font-semibold">Previously Generated Outreach Message</div>
                <div className="rounded-md border border-[#d7dde5] bg-[#fbfcfd] p-3 text-sm text-[#4c5565] whitespace-pre-wrap">
                  {outboundMessageForLead(conversationLead) || 'No outbound message saved yet.'}
                </div>
              </div>

              <div>
                <div className="flex flex-wrap gap-2">
                  <button className="command-button" onClick={copyGeneratedResponse} type="button">
                    Copy Latest Response
                  </button>
                  <button className="command-button" onClick={openConversationLinkedIn} type="button">
                    Open LinkedIn
                  </button>
                  <button className="command-button" onClick={copyOriginalOutreach} type="button">
                    Copy Original Outreach
                  </button>
                </div>
              </div>

              <div>
                <div className="mb-2 text-sm font-semibold">Conversation Thread</div>
                <div className="max-h-48 space-y-2 overflow-y-auto">
                  {visibleConversationThread.length === 0 && (
                    <div className="rounded-md border border-dashed border-[#d7dde5] bg-[#fbfcfd] p-3 text-sm text-[#667085]">
                      No conversation messages saved for this lead yet.
                    </div>
                  )}
                  {visibleConversationThread.map((item, index) => (
                    <div className="rounded-md border border-[#d7dde5] bg-white p-3 text-sm" key={`${item.type}-${item.timestamp}-${index}`}>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#667085]">
                        <span className="font-semibold text-[#1c2430]">{conversationTypeLabel(item.type)}</span>
                        <span>{formatSearchDate(item.timestamp)}</span>
                      </div>
                      <div className="mt-2 whitespace-pre-wrap text-[#4c5565]">{item.message}</div>
                    </div>
                  ))}
                </div>
              </div>

              <TextAreaField label="Paste LinkedIn reply here" value={conversationReply} onChange={setConversationReply} />

              <div className="flex flex-wrap gap-2">
                <button className="primary-button" disabled={conversationLoading} onClick={saveConversationReply} type="button">
                  {conversationLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
                  Save Reply
                </button>
                <button className="command-button" onClick={() => setConversationReply('')} type="button">
                  Clear Reply
                </button>
              </div>

              {conversationResponse && (
                <div className="space-y-3 border-t border-[#d7dde5] pt-4">
                  <label className="field-label">
                    Generated Follow-up Response
                    <textarea
                      className="field-textarea"
                      value={conversationResponse.generated_response || ''}
                      onChange={(event) => setConversationResponse((current) => ({ ...current, generated_response: event.target.value }))}
                    />
                  </label>
                  <div className="grid gap-3 text-sm md:grid-cols-2">
                    <InfoBlock label="Reply Intent" value={conversationResponse.reply_intent || 'Neutral'} />
                    <InfoBlock label="Next Action" value={conversationResponse.next_action || '-'} />
                  </div>
                  <button className="command-button" onClick={copyGeneratedResponse} type="button">
                    Copy Latest Response
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function Field({ label, value, onChange }) {
  return (
    <label className="field-label">
      {label}
      <input className="field-input" value={value} onChange={(event) => onChange(event.target.value)} />
    </label>
  )
}

function TextAreaField({ label, value, onChange, placeholder = '' }) {
  return (
    <label className="field-label">
      {label}
      <textarea className="field-textarea" value={value} placeholder={placeholder} onChange={(event) => onChange(event.target.value)} />
    </label>
  )
}

function SummaryCard({ label, value, icon: Icon }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3 shadow-sm flex items-center justify-between">
      <div className="space-y-0.5">
        <span className="text-[11px] font-bold uppercase tracking-wider text-slate-400">{label}</span>
        <div className="text-lg font-bold text-slate-800">{value}</div>
      </div>
      <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-50 text-slate-500">
        <Icon className="h-4 w-4" />
      </span>
    </div>
  )
}

function Metric({ label, value }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50/50 px-4 py-2 text-center">
      <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{label}</div>
      <div className="text-base font-bold text-slate-700 mt-0.5">{value}</div>
    </div>
  )
}

function InfoBlock({ label, value }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50/50 p-3">
      <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{label}</div>
      <div className="mt-1 break-words text-xs font-semibold text-slate-700">{value}</div>
    </div>
  )
}

function ApiState({ state, health }) {
  if (state === 'checking') {
    return (
      <span className="inline-flex items-center gap-1 text-slate-400">
        <Loader2 className="h-3 w-3 animate-spin" />
        Checking API
      </span>
    )
  }
  if (state === 'online') {
    return (
      <span className="inline-flex flex-wrap items-center gap-1 text-emerald-700">
        <span className="h-2 w-2 rounded bg-emerald-500" />
        API Online
        {health && (
          <span className="text-slate-400">
            ({health.serperConfigured ? 'Serper' : 'SERPER_API_KEY missing'} / Rule scoring / CSV)
          </span>
        )}
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1 text-rose-700">
      <span className="h-2 w-2 rounded bg-rose-500" />
      API Offline
    </span>
  )
}

function ExternalLinkCell({ href, label }) {
  if (!href) return <span className="text-slate-400">-</span>
  return (
    <a className="inline-flex max-w-full items-center gap-1 truncate text-[#0284c7] hover:text-[#0369a1] hover:underline font-semibold text-xs" href={href} target="_blank" rel="noreferrer">
      <span className="truncate">{label}</span>
      <ExternalLink className="h-3 w-3 shrink-0" />
    </a>
  )
}

function ScoreBadge({ score }) {
  const numScore = Number(score) || 0
  let colorClasses = "bg-slate-50 text-slate-600 border-slate-200"
  if (numScore >= 80) {
    colorClasses = "bg-emerald-50 text-emerald-700 border-emerald-200 font-semibold"
  } else if (numScore >= 50) {
    colorClasses = "bg-amber-50 text-amber-700 border-amber-200 font-semibold"
  } else if (numScore > 0) {
    colorClasses = "bg-rose-50 text-rose-700 border-rose-200 font-semibold"
  }
  return (
    <span className={`inline-flex items-center justify-center rounded-full border px-2.5 py-0.5 text-xs ${colorClasses}`}>
      {score || '-'}
    </span>
  )
}

function buildLinkedInMessage(lead, companyName, serviceProvided) {
  const leadName = valueOrNull(lead.name)
  const leadCompany = valueOrNull(lead.company)
  const greeting = leadName ? `Hi ${leadName},` : 'Hi there,'
  const workSentence = leadCompany
    ? `I came across your profile and noticed your work at ${leadCompany}.`
    : 'I came across your profile and wanted to connect.'
  const sender = companyName

  return `${greeting}

${workSentence}

We at ${sender} provide ${serviceProvided}, and I believe there may be opportunities where our solutions could support organizations like yours.

I would be glad to connect and explore whether there is any potential fit between our offerings and your business needs.

Looking forward to connecting.

Best regards,
${sender}`
}

function sortLeads(leads, sortBy) {
  return [...leads].sort((a, b) => {
    if (sortBy === 'name') {
      const nameA = String(a.name || '').trim().toLowerCase()
      const nameB = String(b.name || '').trim().toLowerCase()

      if (!nameA && !nameB) return 0
      if (!nameA) return 1
      if (!nameB) return -1

      return nameA.localeCompare(nameB)
    }

    if (sortBy === 'score') {
      const scoreA = Number(a.ai_score ?? a.score)
      const scoreB = Number(b.ai_score ?? b.score)
      const validA = !Number.isNaN(scoreA)
      const validB = !Number.isNaN(scoreB)

      if (!validA && !validB) return 0
      if (!validA) return 1
      if (!validB) return -1

      return scoreB - scoreA
    }

    return 0
  })
}

function manualSearchCriteria(form) {
  return {
    industry: valueOrNull(form.industry),
    location: valueOrNull(form.location),
    job_title: valueOrNull(form.job_title),
    company_size: null,
    keywords: valueOrNull(form.keywords),
  }
}

function parseIcpDescription(description) {
  const text = String(description || '')
  const lowerText = text.toLowerCase()
  const keywords = extractIcpKeywords(lowerText)

  return {
    industry: extractIcpIndustry(lowerText),
    location: extractIcpLocation(text),
    job_title: extractIcpJobTitle(lowerText),
    company_size: extractIcpCompanySize(lowerText),
    keywords: keywords.length ? keywords.join(', ') : null,
  }
}

function extractIcpJobTitle(text) {
  const titlePatterns = [
    ['founders', 'Founder'],
    ['founder', 'Founder'],
    ['co-founders', 'Co-Founder'],
    ['cofounders', 'Co-Founder'],
    ['co-founder', 'Co-Founder'],
    ['ceos', 'CEO'],
    ['ceo', 'CEO'],
    ['ctos', 'CTO'],
    ['cto', 'CTO'],
    ['directors', 'Director'],
    ['director', 'Director'],
    ['vps', 'VP'],
    ['vice president', 'VP'],
    ['heads of growth', 'Head of Growth'],
    ['head of growth', 'Head of Growth'],
    ['heads of sales', 'Head of Sales'],
    ['head of sales', 'Head of Sales'],
    ['owners', 'Owner'],
    ['owner', 'Owner'],
  ]
  return titlePatterns.find(([needle]) => text.includes(needle))?.[1] || null
}

function extractIcpIndustry(text) {
  const industryPatterns = [
    ['saas', 'SaaS'],
    ['software', 'Software'],
    ['ai', 'AI'],
    ['automation', 'Automation'],
    ['fintech', 'Fintech'],
    ['edtech', 'EdTech'],
    ['healthcare', 'Healthcare'],
    ['ecommerce', 'Ecommerce'],
    ['e-commerce', 'Ecommerce'],
    ['marketing', 'Marketing'],
    ['real estate', 'Real Estate'],
    ['logistics', 'Logistics'],
    ['agency', 'Agency'],
    ['consulting', 'Consulting'],
  ]
  return industryPatterns.find(([needle]) => text.includes(needle))?.[1] || null
}

function extractIcpLocation(text) {
  const normalized = String(text || '')
  const knownLocations = [
    'Coimbatore',
    'India',
    'United States',
    'USA',
    'United Kingdom',
    'UK',
    'Canada',
    'Australia',
    'Singapore',
    'UAE',
    'Dubai',
    'Bengaluru',
    'Bangalore',
    'Chennai',
    'Mumbai',
    'Delhi',
    'Hyderabad',
    'Pune',
  ]
  const found = knownLocations.find((location) => new RegExp(`\\b${escapeRegExp(location)}\\b`, 'i').test(normalized))
  if (found) return found

  const locationMatch = normalized.match(/\bin\s+([A-Z][A-Za-z .'-]{2,40})(?:\s+with|\s+who|\s+that|\.|,|$)/)
  return locationMatch ? locationMatch[1].trim() : null
}

function extractIcpCompanySize(text) {
  const rangeMatch = text.match(/\b(\d{1,5})\s*(?:-|to|–|—)\s*(\d{1,5})\s*(?:employees|employee|people|staff|team members)?\b/i)
  if (rangeMatch) return `${rangeMatch[1]}-${rangeMatch[2]}`

  const plusMatch = text.match(/\b(\d{1,5})\s*\+\s*(?:employees|employee|people|staff|team members)?\b/i)
  if (plusMatch) return `${plusMatch[1]}+`

  return null
}

function extractIcpKeywords(text) {
  const keywordPatterns = [
    ['ai', 'AI'],
    ['artificial intelligence', 'AI'],
    ['automation', 'Automation'],
    ['workflow', 'Workflow'],
    ['lead generation', 'Lead Generation'],
    ['outreach', 'Outreach'],
    ['crm', 'CRM'],
    ['sales', 'Sales'],
    ['marketing', 'Marketing'],
    ['support', 'Support'],
    ['b2b', 'B2B'],
    ['software', 'Software'],
  ]
  return [...new Set(keywordPatterns.filter(([needle]) => text.includes(needle)).map(([, value]) => value))]
}

function addGeneratedMessageFields(leads, form) {
  const companyName = valueOrNull(form.company_name)
  const serviceProvided = valueOrNull(form.service_provided)
  if (!companyName || !serviceProvided) return leads

  const messageCreatedAt = new Date().toISOString()
  return leads.map((lead) => ({
    ...lead,
    generated_message: buildLinkedInMessage(lead, companyName, serviceProvided),
    outbound_message: buildLinkedInMessage(lead, companyName, serviceProvided),
    message_created_at: messageCreatedAt,
  }))
}

function outboundMessageForLead(lead) {
  return lead?.outbound_message || lead?.generated_message || ''
}

function hasLeadFollowUp(lead) {
  return Boolean(latestCustomerReply(lead) || latestGeneratedResponse(lead))
}

function latestGeneratedResponse(lead, history) {
  const events = normalizeConversationEvents(history || lead?.conversation_history)
  return latestConversationMessage(events, 'generated_response') || lead?.latest_generated_response || lead?.generated_response || ''
}

function latestCustomerReply(lead, history) {
  const events = normalizeConversationEvents(history || lead?.conversation_history)
  return latestConversationMessage(events, 'customer_reply') || lead?.latest_customer_reply || lead?.customer_reply || ''
}

function latestConversationTimestamp(history) {
  const events = normalizeConversationEvents(history)
  return events.length ? events[events.length - 1].timestamp : ''
}

function latestConversationMessage(events, type) {
  for (let index = events.length - 1; index >= 0; index -= 1) {
    if (events[index].type === type && valueOrNull(events[index].message)) {
      return events[index].message
    }
  }
  return ''
}

function conversationThreadForLead(lead, history) {
  if (!lead) return []
  const events = normalizeConversationEvents(history?.length ? history : lead.conversation_history)
  const hasOutbound = events.some((item) => item.type === 'outbound')
  const outbound = outboundMessageForLead(lead)
  if (!hasOutbound && outbound) {
    return [
      {
        type: 'outbound',
        message: outbound,
        timestamp: lead.message_created_at || lead.last_conversation_at || '',
        lead_id: leadId(lead),
        linkedin_url: lead.linkedin_profile_url || '',
        lead_name: lead.name || '',
        lead_company: lead.company || '',
      },
      ...events,
    ]
  }
  return events
}

function normalizeConversationEvents(history) {
  if (!Array.isArray(history)) return []

  return history.flatMap((item) => {
    if (!item) return []
    if (item.type && item.message) {
      return [{
        type: item.type,
        message: item.message,
        timestamp: item.timestamp || '',
        lead_id: item.lead_id || item.linkedin_url || '',
        linkedin_url: item.linkedin_url || '',
        lead_name: item.lead_name || '',
        lead_company: item.lead_company || '',
      }]
    }

    const timestamp = item.timestamp || item.last_conversation_at || item.last_reply_at || ''
    const legacyEvents = []
    if (item.outbound_message) {
      legacyEvents.push({ type: 'outbound', message: item.outbound_message, timestamp })
    }
    if (item.customer_reply || item.latest_customer_reply) {
      legacyEvents.push({ type: 'customer_reply', message: item.customer_reply || item.latest_customer_reply, timestamp })
    }
    if (item.generated_response || item.latest_generated_response) {
      legacyEvents.push({ type: 'generated_response', message: item.generated_response || item.latest_generated_response, timestamp })
    }
    return legacyEvents
  }).filter((item) => valueOrNull(item.message))
}

function appendLocalConversationEvent(history, event) {
  return [...normalizeConversationEvents(history), event]
}

function conversationTypeLabel(type) {
  if (type === 'outbound') return 'Outbound Message'
  if (type === 'customer_reply') return 'Customer Reply'
  if (type === 'generated_response') return 'Generated Response'
  return 'Conversation Message'
}

function conversationIdentity(lead) {
  return valueOrNull(lead?.linkedin_profile_url) || leadId(lead)
}

function conversationQuery(lead) {
  const linkedinUrl = valueOrNull(lead?.linkedin_profile_url)
  if (linkedinUrl) return `linkedin_url=${encodeURIComponent(linkedinUrl)}`

  const id = leadId(lead)
  return id ? `lead_id=${encodeURIComponent(id)}` : ''
}

function leadMatchesIdentity(lead, identity) {
  if (!lead) return false
  if (!identity) return false
  return valueOrNull(lead?.linkedin_profile_url) === identity || leadId(lead) === identity
}

function leadId(lead) {
  if (!lead) return ''
  return lead?.linkedin_profile_url || `${lead?.name || 'lead'}-${lead?.company || 'company'}`
}

function createSearchId(timestamp) {
  return `search_${String(timestamp || Date.now()).replace(/[^0-9A-Za-z]+/g, '_')}_${Math.random().toString(36).slice(2, 8)}`
}

function leadsMatchSearch(currentLeads, search) {
  if (!Array.isArray(currentLeads) || !Array.isArray(search.leads)) return false
  if (currentLeads.length !== search.leads.length) return false
  const currentUrls = currentLeads.map((lead) => lead.linkedin_profile_url).join('|')
  const searchUrls = search.leads.map((lead) => lead.linkedin_profile_url).join('|')
  return currentUrls === searchUrls
}

function truncateText(value, maxLength) {
  const text = String(value || '')
  if (text.length <= maxLength) return text
  return `${text.slice(0, maxLength - 3).trim()}...`
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function valueOrNull(value) {
  const trimmed = String(value || '').trim()
  return trimmed || null
}

function loadRecentSearches() {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(RECENT_SEARCHES_KEY))
    if (!Array.isArray(parsed)) return []
    return parsed.slice(0, 25).map((search, index) => ({
      id: search.id || `${Date.now()}-${index}`,
      timestamp: search.timestamp || search.searched_at || '',
      search_type: search.search_type || 'manual',
      search_input: search.search_input || search.label || recentSearchLabel(search.criteria || search),
      criteria: {
        industry: search.criteria?.industry || search.industry || '',
        location: search.criteria?.location || search.location || '',
        job_title: search.criteria?.job_title || search.job_title || '',
        company_size: search.criteria?.company_size || search.company_size || '',
        keywords: search.criteria?.keywords || search.keywords || '',
        max_results: search.criteria?.max_results || search.max_results || 25,
      },
      csv_file_path: search.csv_file_path || '',
      csv_filename: search.csv_filename || filenameFromPath(search.csv_file_path),
      lead_count: Number(search.lead_count || search.result_count || 0),
      leads: Array.isArray(search.leads) ? search.leads : [],
    }))
  } catch {
    return []
  }
}

function recentSearchLabel(search) {
  return [search.job_title, search.industry, search.location].filter(Boolean).join(' / ') || 'LinkedIn search'
}

function recentSearchMeta(search) {
  const parts = []
  parts.push(search.search_type === 'icp' ? 'ICP' : 'Manual')
  if (search.criteria?.max_results) parts.push(`Max ${search.criteria.max_results}`)
  if (search.timestamp) parts.push(formatSearchDate(search.timestamp))
  return parts.join(' / ') || 'Recent search'
}

function filenameFromPath(value) {
  if (!value) return ''
  return String(value).split(/[\\/]/).pop()
}

function formatSearchDate(value) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(date)
}

function emptyTableMessage({ loading, loadingPhase, error, hasSearched }) {
  if (loading) return loadingPhase
  if (error) return 'Discovery failed. See the error above.'
  if (hasSearched) return 'No scored LinkedIn leads found for the provided search criteria.'
  return 'Run LinkedIn Discovery to populate the CRM table.'
}

function normalizeApiUrl(value) {
  const normalized = String(value || '').replace(/\/+$/, '')
  return normalized.endsWith('/api') ? normalized.slice(0, -4) : normalized
}

function connectionErrorMessage(error, apiUrl) {
  const message = String(error?.message || '')
  const backendLabel = apiUrl || 'the /api backend proxy'
  if (message.includes('Failed to fetch') || error instanceof TypeError) {
    return `Backend server is not running at ${backendLabel}`
  }
  return `Cannot connect to backend at ${backendLabel}: ${message || 'network error'}`
}

export default App

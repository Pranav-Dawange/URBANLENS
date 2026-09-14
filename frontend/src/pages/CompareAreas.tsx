import React, { useState, useEffect, useCallback } from 'react';
import { Loader2, Scale, Plus, X } from 'lucide-react';
import { getWards, getWard, type Ward } from '../api/api';
import { useApi } from '../hooks/useApi';
import styles from './Page.module.css';

function cleanWardName(name: string): string {
  return name.replace(/^Admin Ward \d+\s*/i, '').replace(/^- /, '');
}

function round2(val: number | null | undefined): string {
  if (val == null) return 'N/A';
  return val.toFixed(2);
}

export default function CompareAreas() {
  // We allow comparing 2 or 3 wards. Initialize with 2 slots.
  const [selectedIds, setSelectedIds] = useState<string[]>(['', '']);
  
  // To populate the dropdown options
  const { data: allWards, loading: wardsLoading, error: wardsError, execute: fetchWards } = useApi(useCallback(getWards, []));
  
  // Data for the currently selected wards
  const [comparisonData, setComparisonData] = useState<(Ward | null)[]>([]);
  const [loadingComparison, setLoadingComparison] = useState(false);
  const [comparisonError, setComparisonError] = useState<string | null>(null);

  useEffect(() => {
    fetchWards();
  }, [fetchWards]);

  // When selectedIds change, fetch the individual ward data
  useEffect(() => {
    async function loadComparisons() {
      // Create an array of nulls matching the length of selectedIds
      const newData: (Ward | null)[] = Array(selectedIds.length).fill(null);
      
      const validIds = selectedIds.filter(id => id.trim() !== '');
      if (validIds.length === 0) {
        setComparisonData(newData);
        return;
      }

      setLoadingComparison(true);
      setComparisonError(null);
      
      try {
        // Fetch only the selected IDs, preserving their order via index mapping
        const fetchPromises = selectedIds.map(async (id) => {
          if (!id) return null;
          return await getWard(id);
        });
        
        const results = await Promise.all(fetchPromises);
        setComparisonData(results);
      } catch (err) {
        setComparisonError(err instanceof Error ? err.message : 'Failed to fetch comparison data');
      } finally {
        setLoadingComparison(false);
      }
    }
    
    loadComparisons();
  }, [selectedIds]);

  const handleSelectWard = (index: number, newId: string) => {
    setSelectedIds(prev => {
      const next = [...prev];
      next[index] = newId;
      return next;
    });
  };

  const addWardColumn = () => {
    if (selectedIds.length < 3) {
      setSelectedIds(prev => [...prev, '']);
    }
  };

  const removeWardColumn = (index: number) => {
    if (selectedIds.length > 2) {
      setSelectedIds(prev => prev.filter((_, i) => i !== index));
    }
  };

  // Metrics to display
  const metrics = [
    { key: 'mean_predicted_lst', label: 'Predicted LST (°C)', format: round2 },
    { key: 'mean_ndvi', label: 'NDVI (Vegetation)', format: round2 },
    { key: 'mean_ndbi', label: 'NDBI (Built-up)', format: round2 },
    { key: 'mean_population', label: 'Population', format: (val: number | null | undefined) => val != null ? Math.round(val).toLocaleString() : 'N/A' },
    { key: 'priority_score', label: 'Priority Score', format: (val: number | null | undefined) => val != null ? `${round2(val)} / 1.0` : 'Not Available' }
  ];

  return (
    <div className={styles.pageWrap}>
      <header className={styles.pageHeader}>
        <h1>Compare Areas</h1>
        <p>Side-by-side environmental and thermal risk comparison of Pune Wards.</p>
      </header>

      {/* Selector Section */}
      <section className={styles.card}>
        <div className={styles.cardHeader}>
          <Scale size={20} color="#3b82f6" />
          <h2>Select Wards to Compare</h2>
        </div>
        
        {wardsLoading ? (
          <div className={styles.loadingState}><Loader2 size={16} className={styles.spin} /> Loading wards...</div>
        ) : wardsError ? (
          <div className={styles.errorState}>Failed to load wards: {wardsError.message}</div>
        ) : (
          <div className={styles.compareControlsRow}>
            {selectedIds.map((id, idx) => (
              <div key={idx} className={styles.compareSelectorCol}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
                  <label className={styles.label}>Ward {idx + 1}</label>
                  {selectedIds.length > 2 && (
                    <button 
                      className={styles.iconBtn} 
                      onClick={() => removeWardColumn(idx)}
                      title="Remove column"
                    >
                      <X size={14} color="#ef4444" />
                    </button>
                  )}
                </div>
                <select 
                  className={styles.select}
                  value={id}
                  onChange={(e) => handleSelectWard(idx, e.target.value)}
                  style={{ width: '100%' }}
                >
                  <option value="">-- Select Ward --</option>
                  {allWards?.map(w => (
                    <option 
                      key={w.ward_id} 
                      value={w.ward_id}
                      disabled={selectedIds.includes(w.ward_id) && id !== w.ward_id}
                    >
                      {cleanWardName(w.ward_name)}
                    </option>
                  ))}
                </select>
              </div>
            ))}

            {selectedIds.length < 3 && (
              <div className={styles.compareSelectorCol} style={{ display: 'flex', alignItems: 'flex-end' }}>
                <button className={styles.btnSecondary} onClick={addWardColumn}>
                  <Plus size={16} /> Add Ward
                </button>
              </div>
            )}
          </div>
        )}
      </section>

      {/* Comparison Table Section */}
      {comparisonError ? (
        <div className={styles.errorState}>Error fetching ward details: {comparisonError}</div>
      ) : loadingComparison ? (
        <div className={styles.loadingState}><Loader2 size={16} className={styles.spin} /> Fetching comparison data...</div>
      ) : (
        <section className={styles.card} style={{ overflowX: 'auto' }}>
          <table className={styles.compareTable}>
            <thead>
              <tr>
                <th style={{ width: '25%' }}>Metric</th>
                {selectedIds.map((id, idx) => {
                  const ward = comparisonData[idx];
                  return (
                    <th key={idx} style={{ width: `${75 / selectedIds.length}%` }}>
                      {ward ? cleanWardName(ward.ward_name) : '...'}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {metrics.map(metric => (
                <tr key={metric.key}>
                  <td className={styles.metricLabel}>{metric.label}</td>
                  {selectedIds.map((id, idx) => {
                    const ward = comparisonData[idx];
                    if (!ward) return <td key={idx} className={styles.emptyCell}>-</td>;
                    // @ts-ignore dynamic key access
                    const val = ward[metric.key];
                    return (
                      <td key={idx} className={styles.metricValue}>
                        {metric.format(val)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </div>
  );
}
